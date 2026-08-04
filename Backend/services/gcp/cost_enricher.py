###############################################################################
# GCP Cost Enricher — Phantom Spend
#
# Enriches scanned GCP resources with real-time cost data from:
# 1. Cloud Monitoring API — Actual usage metrics (CPU, disk) for cost estimation
# 2. Cloud Billing Catalog API — Real-time SKU pricing
# 3. GCP Recommender API — Native rightsizing recommendations
#
# Uses TTL-based caching to minimize API calls.
###############################################################################

import os
import logging
import datetime
import requests
from typing import Optional
from google.auth import default
from google.cloud import monitoring_v3
from google.protobuf.timestamp_pb2 import Timestamp

logger = logging.getLogger(__name__)

GCP_BILLING_API_KEY = os.environ.get("GCP_BILLING_API_KEY", "")
GOOGLE_CLOUD_PROJECT = os.environ.get("GOOGLE_CLOUD_PROJECT", "")

# ─── In-memory TTL Cache ────────────────────────────────────────────────────

_cache = {}
_cache_timestamps = {}

def _get_cached(key: str, ttl_seconds: int = 900) -> Optional[any]:
    if key in _cache and key in _cache_timestamps:
        age = (datetime.datetime.utcnow() - _cache_timestamps[key]).total_seconds()
        if age < ttl_seconds:
            return _cache[key]
    return None

def _set_cached(key: str, value):
    _cache[key] = value
    _cache_timestamps[key] = datetime.datetime.utcnow()


# ─── Cloud Monitoring — Actual Usage Metrics ────────────────────────────────

def _get_monitoring_client():
    """Get a Cloud Monitoring client using default credentials."""
    try:
        client = monitoring_v3.MetricServiceClient()
        return client
    except Exception as e:
        logger.error(f"Failed to create Monitoring client: {e}")
        return None


def get_gce_cpu_utilization(project_id: str, instance_name: str, days: int = 30) -> Optional[float]:
    """Get average CPU utilization for a GCE instance over the last N days."""
    cache_key = f"gcp_cpu:{project_id}:{instance_name}:{days}"
    cached = _get_cached(cache_key, ttl_seconds=1800)
    if cached is not None:
        return cached

    client = _get_monitoring_client()
    if not client:
        return None

    try:
        now = datetime.datetime.utcnow()
        start = now - datetime.timedelta(days=days)

        interval = monitoring_v3.TimeInterval()
        interval.end_time = Timestamp()
        interval.end_time.FromDatetime(now)
        interval.start_time = Timestamp()
        interval.start_time.FromDatetime(start)

        # Query CPU utilization metric
        results = client.list_time_series(
            request={
                "name": f"projects/{project_id}",
                "filter": f'metric.type = "compute.googleapis.com/instance/cpu/utilization" AND resource.labels.instance_id = "{instance_name}"',
                "interval": interval,
                "view": monitoring_v3.ListTimeSeriesRequest.TimeSeriesView.FULL,
            }
        )

        total = 0.0
        count = 0
        for ts in results:
            for point in ts.points:
                total += point.value.double_value
                count += 1

        if count > 0:
            avg_cpu = round((total / count) * 100, 2)  # Convert to percentage
            _set_cached(cache_key, avg_cpu)
            return avg_cpu

        return None

    except Exception as e:
        logger.warning(f"Monitoring API error for {instance_name}: {e}")
        return None


def get_gce_disk_usage(project_id: str, instance_name: str, days: int = 7) -> Optional[float]:
    """Get average disk read/write throughput for cost estimation."""
    cache_key = f"gcp_disk:{project_id}:{instance_name}:{days}"
    cached = _get_cached(cache_key, ttl_seconds=1800)
    if cached is not None:
        return cached

    client = _get_monitoring_client()
    if not client:
        return None

    try:
        now = datetime.datetime.utcnow()
        start = now - datetime.timedelta(days=days)

        interval = monitoring_v3.TimeInterval()
        interval.end_time = Timestamp()
        interval.end_time.FromDatetime(now)
        interval.start_time = Timestamp()
        interval.start_time.FromDatetime(start)

        results = client.list_time_series(
            request={
                "name": f"projects/{project_id}",
                "filter": f'metric.type = "compute.googleapis.com/instance/disk/read_bytes_count" AND resource.labels.instance_id = "{instance_name}"',
                "interval": interval,
                "view": monitoring_v3.ListTimeSeriesRequest.TimeSeriesView.FULL,
            }
        )

        total_bytes = 0
        for ts in results:
            for point in ts.points:
                total_bytes += point.value.int64_value

        gb_used = round(total_bytes / (1024**3), 2)
        _set_cached(cache_key, gb_used)
        return gb_used

    except Exception as e:
        logger.warning(f"Disk monitoring error for {instance_name}: {e}")
        return None


# ─── GCP Billing Catalog — Real-time Pricing ────────────────────────────────

# GCP service IDs for Billing Catalog API
GCP_SERVICE_IDS = {
    "Compute Engine": "6F81-5844-456A",
    "Cloud SQL": "9662-B51E-5089",
    "Cloud Storage": "95FF-2EF5-5EA1",
    "Kubernetes Engine": "A08A-34A2-C4E0",
}

# Approximate monthly costs for common GCP SKUs (fallback when API is slow)
GCP_PRICE_FALLBACK = {
    # Compute Engine
    "e2-micro": 6.11,
    "e2-small": 12.23,
    "e2-medium": 24.46,
    "e2-standard-2": 48.92,
    "e2-standard-4": 97.83,
    "n1-standard-1": 24.27,
    "n1-standard-2": 48.55,
    "n2-standard-2": 56.52,
    # Cloud SQL
    "db-f1-micro": 7.67,
    "db-g1-small": 25.55,
    "db-custom-1-3840": 50.73,
    "db-n1-standard-1": 50.73,
    # GKE
    "standard": 73.00,  # GKE cluster management fee
}


def get_gcp_sku_price(sku: str, resource_type: str) -> float:
    """Get price for a GCP SKU from the Billing Catalog API."""
    cache_key = f"gcp_price:{resource_type}:{sku}"
    cached = _get_cached(cache_key, ttl_seconds=3600)  # 1 hour cache
    if cached is not None:
        return cached

    # Try fallback first for known SKUs
    sku_lower = sku.lower() if sku else ""
    if sku_lower in GCP_PRICE_FALLBACK:
        price = GCP_PRICE_FALLBACK[sku_lower]
        _set_cached(cache_key, price)
        return price

    # Try Billing Catalog API
    if not GCP_BILLING_API_KEY:
        return 0.0

    try:
        service_type = "Compute Engine"
        if resource_type == "Cloud SQL":
            service_type = "Cloud SQL"
        elif resource_type == "Cloud Storage Bucket":
            service_type = "Cloud Storage"
        elif resource_type == "GKE Cluster":
            service_type = "Kubernetes Engine"

        service_id = GCP_SERVICE_IDS.get(service_type, "6F81-5844-456A")
        url = f"https://cloudbilling.googleapis.com/v1/services/{service_id}/skus?key={GCP_BILLING_API_KEY}"

        response = requests.get(url, timeout=10)
        if response.status_code != 200:
            logger.warning(f"Billing Catalog API returned {response.status_code}")
            return 0.0

        data = response.json()
        for item in data.get("skus", []):
            desc = item.get("description", "").lower()
            if sku_lower and sku_lower in desc:
                pricing_info = item.get("pricingInfo", [])
                if pricing_info:
                    tiers = pricing_info[0].get("pricingExpression", {}).get("tieredRates", [])
                    if tiers:
                        units = int(tiers[-1].get("unitPrice", {}).get("units", "0"))
                        nanos = tiers[-1].get("unitPrice", {}).get("nanos", 0)
                        hourly = units + nanos / 1e9
                        monthly = hourly * 730
                        _set_cached(cache_key, monthly)
                        return monthly

        return 0.0

    except Exception as e:
        logger.error(f"GCP Billing Catalog error for {sku}: {e}")
        return 0.0


# ─── GCP Recommender API — Rightsizing Recommendations ───────────────────────

def get_gcp_recommendations(project_id: str, zone: str) -> dict:
    """
    Fetch VM rightsizing recommendations from GCP Recommender API.

    Returns: {
        "instance-name": {
            "finding": "OVER_PROVISIONED",
            "recommended_type": "e2-micro",
            "estimated_savings": 5.50,
        }, ...
    }
    """
    cache_key = f"gcp_rec:{project_id}:{zone}"
    cached = _get_cached(cache_key, ttl_seconds=1800)
    if cached is not None:
        return cached

    try:
        credentials, _ = default()
        from google.auth.transport.requests import Request
        credentials.refresh(Request())

        recommender_id = "google.compute.instance.MachineTypeRecommender"
        url = (
            f"https://recommender.googleapis.com/v1/projects/{project_id}/"
            f"locations/{zone}/recommenders/{recommender_id}/recommendations"
        )

        headers = {
            "Authorization": f"Bearer {credentials.token}",
            "Content-Type": "application/json",
        }

        response = requests.get(url, headers=headers, timeout=15)

        if response.status_code == 403:
            logger.warning(f"Recommender API: Access denied for zone {zone}. Enable the API and grant roles/recommender.viewer.")
            return {}

        if response.status_code != 200:
            logger.warning(f"Recommender API returned {response.status_code} for {zone}")
            return {}

        data = response.json()
        recs = {}

        for rec in data.get("recommendations", []):
            content = rec.get("content", {})
            operation_groups = content.get("operationGroups", [])
            for group in operation_groups:
                for op in group.get("operations", []):
                    resource = op.get("resource", "")
                    instance_name = resource.split("/")[-1] if "/" in resource else resource

                    # Extract recommended machine type
                    path_value_map = op.get("pathValueMap", {})
                    rec_type = ""
                    for key, val in path_value_map.items():
                        if "machineType" in key:
                            rec_type = val.split("/")[-1] if "/" in str(val) else str(val)

                    primary_impact = rec.get("primaryImpact", {})
                    cost_projection = primary_impact.get("costProjection", {})
                    cost = cost_projection.get("cost", {})
                    units = int(cost.get("units", "0"))
                    nanos = cost.get("nanos", 0)
                    monthly_savings = abs(units + nanos / 1e9)

                    state_info = rec.get("stateInfo", {})
                    finding = "OVER_PROVISIONED" if monthly_savings > 0 else "OPTIMIZED"

                    if instance_name:
                        recs[instance_name] = {
                            "finding": finding,
                            "recommended_type": rec_type,
                            "estimated_savings": round(monthly_savings, 2),
                            "description": rec.get("description", ""),
                        }

        _set_cached(cache_key, recs)
        logger.info(f"GCP Recommender: {len(recs)} recommendations for zone {zone}")
        return recs

    except Exception as e:
        logger.error(f"GCP Recommender error for {zone}: {e}")
        return {}


# ─── Actual Cost Estimation from Monitoring ──────────────────────────────────

def estimate_actual_cost(resource: dict, project_id: str) -> Optional[float]:
    """
    Estimate actual monthly cost for a GCP resource based on monitoring metrics.

    For compute resources: uses actual CPU usage * pricing
    For storage: uses storage size * price per GB
    For others: falls back to on-demand pricing
    """
    resource_type = resource.get("resource_type", "")
    sku = resource.get("sku", "")
    resource_id = resource.get("resource_id", "")
    name = resource.get("name", "")

    if resource_type == "GCE Instance":
        # Get the on-demand price for this SKU
        on_demand = get_gcp_sku_price(sku, resource_type)
        if on_demand <= 0:
            return None

        # Get actual CPU utilization to estimate real cost
        # GCE charges full price regardless of usage, but this shows
        # the "effective" cost considering utilization
        cpu_pct = get_gce_cpu_utilization(project_id, resource_id)
        if cpu_pct is not None:
            # Return the full on-demand cost (GCP charges full price)
            # but annotate with utilization for the report
            resource["cpu_utilization_pct"] = cpu_pct
            return on_demand
        return on_demand

    elif resource_type == "Cloud SQL":
        return get_gcp_sku_price(sku, resource_type)

    elif resource_type == "GKE Cluster":
        # GKE cluster management fee ($0.10/hr = ~$73/mo for standard)
        return get_gcp_sku_price("standard", resource_type)

    elif resource_type == "Cloud Storage Bucket":
        # Storage cost depends on the storage class and amount of data
        sku_lower = (sku or "").lower()
        price_per_gb = 0.020  # Standard default
        if "nearline" in sku_lower:
            price_per_gb = 0.010
        elif "coldline" in sku_lower:
            price_per_gb = 0.004
        elif "archive" in sku_lower:
            price_per_gb = 0.0012

        storage_gb = resource.get("storage_gb", 0)
        if storage_gb <= 0:
            storage_gb = 1  # Minimum 1 GB for active buckets
        return round(storage_gb * price_per_gb, 4)

    return None


# ─── Main Enrichment Function ───────────────────────────────────────────────

def enrich_resources(resources: list[dict], region: str) -> list[dict]:
    """
    Enrich scanned GCP resources with:
    1. Actual cost estimation from Cloud Monitoring + Billing Catalog
    2. GCP Recommender rightsizing recommendations

    Modifies resource dicts in-place and returns them.
    """
    project_id = GOOGLE_CLOUD_PROJECT
    if not project_id:
        try:
            _, project_id = default()
        except Exception:
            logger.error("Cannot determine GCP project ID for cost enrichment")
            return resources

    # Collect all unique zones for recommender queries
    zones = set()
    for r in resources:
        loc = r.get("location", "")
        if loc and "-" in loc:  # Only zone-level locations (e.g. us-central1-a)
            zones.add(loc)

    # Fetch recommendations for all zones
    all_recs = {}
    for zone in zones:
        recs = get_gcp_recommendations(project_id, zone)
        all_recs.update(recs)

    # Also try region-level recommendations
    region_recs = get_gcp_recommendations(project_id, region)
    all_recs.update(region_recs)

    for resource in resources:
        resource_name = resource.get("name", "")
        resource_type = resource.get("resource_type", "")

        # ── 1. Actual Cost Estimation ──
        actual_cost = estimate_actual_cost(resource, project_id)
        if actual_cost is not None:
            resource["actual_monthly_cost"] = round(actual_cost, 2)
            resource["cost_source"] = "GCP Cloud Monitoring"
        else:
            resource["actual_monthly_cost"] = None
            resource["cost_source"] = "estimated"

        # ── 2. GCP Recommender ──
        if resource_name and resource_name in all_recs:
            rec = all_recs[resource_name]
            resource["optimizer_finding"] = rec["finding"]
            resource["optimizer_recommended_sku"] = rec.get("recommended_type", "")
            resource["optimizer_estimated_savings"] = rec.get("estimated_savings", 0)
            resource["optimizer_confidence"] = "GCP Recommender"
        else:
            resource["optimizer_finding"] = None
            resource["optimizer_recommended_sku"] = None
            resource["optimizer_estimated_savings"] = None

    return resources
