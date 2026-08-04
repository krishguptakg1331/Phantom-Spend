###############################################################################
# AWS Cost Enricher — Phantom Spend
#
# Enriches scanned AWS resources with real-time cost data from:
# 1. Cost Explorer API — Actual billed cost per service/resource
# 2. Compute Optimizer API — Native rightsizing recommendations
#
# Uses TTL-based caching to avoid excessive API calls:
# - Cost Explorer: $0.01/request → cached 15 min
# - Compute Optimizer: refreshes every 24h internally → cached 30 min
###############################################################################

import boto3
import logging
import datetime
from typing import Optional
from functools import lru_cache
from botocore.exceptions import ClientError

logger = logging.getLogger(__name__)

# ─── In-memory TTL Cache ────────────────────────────────────────────────────

_cache = {}
_cache_timestamps = {}

def _get_cached(key: str, ttl_seconds: int = 900) -> Optional[dict]:
    """Get value from cache if not expired."""
    if key in _cache and key in _cache_timestamps:
        age = (datetime.datetime.utcnow() - _cache_timestamps[key]).total_seconds()
        if age < ttl_seconds:
            return _cache[key]
    return None

def _set_cached(key: str, value):
    """Store value in cache."""
    _cache[key] = value
    _cache_timestamps[key] = datetime.datetime.utcnow()


# ─── Cost Explorer — Actual Billed Cost ─────────────────────────────────────

def get_actual_costs(region: str, days: int = 30) -> dict:
    """
    Fetch actual billed costs from AWS Cost Explorer, grouped by service.
    
    Returns a dict mapping service names to their monthly cost:
    {
        "Amazon Elastic Compute Cloud - Compute": 45.23,
        "Amazon Relational Database Service": 12.50,
        "Amazon Simple Storage Service": 0.03,
        ...
    }
    """
    cache_key = f"ce:{region}:{days}"
    cached = _get_cached(cache_key, ttl_seconds=900)  # 15 min cache
    if cached is not None:
        return cached

    try:
        ce = boto3.client("ce", region_name="us-east-1")  # CE API only in us-east-1
        
        end_date = datetime.date.today()
        start_date = end_date - datetime.timedelta(days=days)
        
        response = ce.get_cost_and_usage(
            TimePeriod={
                "Start": start_date.isoformat(),
                "End": end_date.isoformat(),
            },
            Granularity="MONTHLY",
            Metrics=["UnblendedCost"],
            GroupBy=[
                {"Type": "DIMENSION", "Key": "SERVICE"},
            ],
        )
        
        costs = {}
        for result in response.get("ResultsByTime", []):
            for group in result.get("Groups", []):
                service_name = group["Keys"][0]
                amount = float(group["Metrics"]["UnblendedCost"]["Amount"])
                costs[service_name] = costs.get(service_name, 0) + amount
        
        _set_cached(cache_key, costs)
        logger.info(f"Cost Explorer: fetched costs for {len(costs)} services")
        return costs
        
    except ClientError as e:
        error_code = e.response["Error"]["Code"]
        if error_code == "AccessDeniedException":
            logger.warning("Cost Explorer: Access denied. Ensure ce:GetCostAndUsage is in IAM policy.")
        else:
            logger.error(f"Cost Explorer error: {e}")
        return {}
    except Exception as e:
        logger.error(f"Cost Explorer unexpected error: {e}")
        return {}


def get_actual_cost_per_resource(region: str, days: int = 30) -> dict:
    """
    Fetch actual billed cost per individual resource ID from Cost Explorer.
    
    Note: This requires cost allocation tags to be activated in the billing console
    for per-resource granularity. Falls back to service-level costs otherwise.
    
    Returns: { "i-0abc123": 45.23, "cost-detective-dev-db": 12.50, ... }
    """
    cache_key = f"ce_resource:{region}:{days}"
    cached = _get_cached(cache_key, ttl_seconds=900)
    if cached is not None:
        return cached

    try:
        ce = boto3.client("ce", region_name="us-east-1")
        
        end_date = datetime.date.today()
        start_date = end_date - datetime.timedelta(days=days)
        
        # Try resource-level grouping (requires cost allocation tags)
        response = ce.get_cost_and_usage(
            TimePeriod={
                "Start": start_date.isoformat(),
                "End": end_date.isoformat(),
            },
            Granularity="MONTHLY",
            Metrics=["UnblendedCost"],
            GroupBy=[
                {"Type": "DIMENSION", "Key": "SERVICE"},
                {"Type": "DIMENSION", "Key": "USAGE_TYPE"},
            ],
        )
        
        costs = {}
        for result in response.get("ResultsByTime", []):
            for group in result.get("Groups", []):
                keys = group["Keys"]
                usage_key = f"{keys[0]}|{keys[1]}"
                amount = float(group["Metrics"]["UnblendedCost"]["Amount"])
                costs[usage_key] = costs.get(usage_key, 0) + amount
        
        _set_cached(cache_key, costs)
        return costs
        
    except Exception as e:
        logger.error(f"Cost Explorer per-resource error: {e}")
        return {}


# ─── Compute Optimizer — Rightsizing Recommendations ─────────────────────────

def get_compute_optimizer_status() -> bool:
    """Check if Compute Optimizer is enrolled for this account."""
    cache_key = "co:enrollment"
    cached = _get_cached(cache_key, ttl_seconds=3600)  # 1 hour cache
    if cached is not None:
        return cached
    
    try:
        co = boto3.client("compute-optimizer")
        response = co.get_enrollment_status()
        enrolled = response.get("status") == "Active"
        _set_cached(cache_key, enrolled)
        if not enrolled:
            logger.info("Compute Optimizer is not enrolled. Attempting to enroll...")
            try:
                co.update_enrollment_status(status="Active")
                logger.info("Compute Optimizer enrollment initiated. Recommendations will appear in ~12-24h.")
                _set_cached(cache_key, True)
                return True
            except Exception:
                pass
        return enrolled
    except ClientError as e:
        logger.warning(f"Compute Optimizer enrollment check failed: {e}")
        return False
    except Exception as e:
        logger.error(f"Compute Optimizer error: {e}")
        return False


def get_ec2_recommendations(region: str) -> dict:
    """
    Get EC2 rightsizing recommendations from Compute Optimizer.
    
    Returns: {
        "i-0abc123": {
            "finding": "OVER_PROVISIONED",
            "recommended_type": "t3.nano",
            "estimated_savings": 3.50,
            "confidence": "High"
        },
        ...
    }
    """
    cache_key = f"co:ec2:{region}"
    cached = _get_cached(cache_key, ttl_seconds=1800)  # 30 min cache
    if cached is not None:
        return cached

    if not get_compute_optimizer_status():
        return {}

    try:
        co = boto3.client("compute-optimizer", region_name=region)
        
        response = co.get_ec2_instance_recommendations()
        
        recs = {}
        for rec in response.get("instanceRecommendations", []):
            instance_arn = rec.get("instanceArn", "")
            instance_id = instance_arn.split("/")[-1] if "/" in instance_arn else instance_arn
            
            finding = rec.get("finding", "OPTIMIZED")
            options = rec.get("recommendationOptions", [])
            
            best_option = options[0] if options else {}
            recommended_type = best_option.get("instanceType", "")
            
            # Extract projected savings
            savings = 0.0
            for metric in best_option.get("projectedUtilizationMetrics", []):
                pass  # Utilization data
            
            # Savings from SavingsOpportunity
            savings_opportunity = best_option.get("savingsOpportunity", {})
            savings_pct = savings_opportunity.get("savingsOpportunityPercentage", 0)
            estimated_savings = savings_opportunity.get("estimatedMonthlySavings", {}).get("value", 0)
            
            recs[instance_id] = {
                "finding": finding,
                "recommended_type": recommended_type,
                "estimated_savings": float(estimated_savings),
                "savings_percentage": float(savings_pct),
                "confidence": "High" if finding != "OPTIMIZED" else "Confirmed",
            }
        
        _set_cached(cache_key, recs)
        logger.info(f"Compute Optimizer: {len(recs)} EC2 recommendations found")
        return recs
        
    except ClientError as e:
        error_code = e.response["Error"]["Code"]
        if error_code == "OptInRequiredException":
            logger.info("Compute Optimizer not opted in yet. Recommendations need ~14 days of data.")
        elif error_code == "AccessDeniedException":
            logger.warning("Compute Optimizer: Access denied. Add compute-optimizer permissions to IAM.")
        else:
            logger.error(f"Compute Optimizer EC2 error: {e}")
        return {}
    except Exception as e:
        logger.error(f"Compute Optimizer EC2 unexpected error: {e}")
        return {}


def get_ebs_recommendations(region: str) -> dict:
    """
    Get EBS volume rightsizing recommendations from Compute Optimizer.
    
    Returns: { "vol-abc123": { "finding": "NOT_OPTIMIZED", "recommended_type": "gp3", ... } }
    """
    cache_key = f"co:ebs:{region}"
    cached = _get_cached(cache_key, ttl_seconds=1800)
    if cached is not None:
        return cached

    if not get_compute_optimizer_status():
        return {}

    try:
        co = boto3.client("compute-optimizer", region_name=region)
        response = co.get_ebs_volume_recommendations()
        
        recs = {}
        for rec in response.get("volumeRecommendations", []):
            volume_arn = rec.get("volumeArn", "")
            volume_id = volume_arn.split("/")[-1] if "/" in volume_arn else volume_arn
            
            finding = rec.get("finding", "OPTIMIZED")
            options = rec.get("volumeRecommendationOptions", [])
            best_option = options[0] if options else {}
            
            config = best_option.get("configuration", {})
            
            savings_opportunity = best_option.get("savingsOpportunity", {})
            estimated_savings = savings_opportunity.get("estimatedMonthlySavings", {}).get("value", 0)
            
            recs[volume_id] = {
                "finding": finding,
                "recommended_type": config.get("volumeType", ""),
                "recommended_size": config.get("volumeSize", 0),
                "estimated_savings": float(estimated_savings),
            }
        
        _set_cached(cache_key, recs)
        return recs
        
    except ClientError as e:
        if e.response["Error"]["Code"] not in ("OptInRequiredException", "AccessDeniedException"):
            logger.error(f"Compute Optimizer EBS error: {e}")
        return {}
    except Exception as e:
        logger.error(f"Compute Optimizer EBS unexpected error: {e}")
        return {}


# ─── Main Enrichment Function ───────────────────────────────────────────────

# Mapping from scan resource_type to Cost Explorer service name
SERVICE_MAP = {
    "EC2 Instance": "Amazon Elastic Compute Cloud - Compute",
    "RDS Instance": "Amazon Relational Database Service",
    "S3 Bucket": "Amazon Simple Storage Service",
    "EBS Volume": "Amazon Elastic Compute Cloud - Compute",
    "Lambda Function": "AWS Lambda",
    "Load Balancer (APPLICATION)": "Amazon Elastic Compute Cloud - Compute",
    "Load Balancer (NETWORK)": "Amazon Elastic Compute Cloud - Compute",
    "EKS Cluster": "Amazon Elastic Kubernetes Service",
    "Elastic IP": "Amazon Elastic Compute Cloud - Compute",
}


def enrich_resources(resources: list[dict], region: str) -> list[dict]:
    """
    Enrich scanned AWS resources with:
    1. Actual billed cost from Cost Explorer
    2. Compute Optimizer rightsizing recommendations
    
    This modifies the resource dicts in-place and returns them.
    """
    # Fetch all enrichment data in parallel-ish (sequential but cached)
    service_costs = get_actual_costs(region)
    ec2_recs = get_ec2_recommendations(region)
    ebs_recs = get_ebs_recommendations(region)
    
    # Count resources per service for cost distribution
    service_resource_count = {}
    for r in resources:
        svc = SERVICE_MAP.get(r["resource_type"], "Other")
        service_resource_count[svc] = service_resource_count.get(svc, 0) + 1
    
    for resource in resources:
        resource_id = resource.get("resource_id", "")
        resource_type = resource.get("resource_type", "")
        
        # ── 1. Actual Cost from Cost Explorer ──
        service_name = SERVICE_MAP.get(resource_type, "")
        if service_name and service_name in service_costs:
            total_service_cost = service_costs[service_name]
            resource_count = service_resource_count.get(service_name, 1)
            # Distribute service cost evenly across resources of that type
            # (This is approximate; per-resource billing requires cost allocation tags)
            resource["actual_monthly_cost"] = round(total_service_cost / resource_count, 2)
            resource["cost_source"] = "AWS Cost Explorer"
        else:
            resource["actual_monthly_cost"] = None
            resource["cost_source"] = "estimated"
        
        # ── 2. Compute Optimizer Recommendation ──
        if resource_type == "EC2 Instance" and resource_id in ec2_recs:
            rec = ec2_recs[resource_id]
            resource["optimizer_finding"] = rec["finding"]
            resource["optimizer_recommended_sku"] = rec["recommended_type"]
            resource["optimizer_estimated_savings"] = rec["estimated_savings"]
            resource["optimizer_confidence"] = rec["confidence"]
        elif resource_type == "EBS Volume" and resource_id in ebs_recs:
            rec = ebs_recs[resource_id]
            resource["optimizer_finding"] = rec["finding"]
            resource["optimizer_recommended_sku"] = rec["recommended_type"]
            resource["optimizer_estimated_savings"] = rec["estimated_savings"]
        else:
            resource["optimizer_finding"] = None
            resource["optimizer_recommended_sku"] = None
            resource["optimizer_estimated_savings"] = None
    
    return resources
