###############################################################################
# Azure Cost Enricher — Phantom Spend
#
# Enriches scanned Azure resources with real-time cost data from:
# 1. Azure Retail Prices API — Actual SKU pricing
# 2. Azure Advisor API — Native rightsizing recommendations
###############################################################################

import logging
import datetime
import requests
import urllib.parse
import subprocess
import json
from typing import Optional

logger = logging.getLogger(__name__)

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

# ─── Azure Retail Prices API ────────────────────────────────────────────────

def get_azure_sku_price(sku: str, location: str, service_family: str) -> float:
    """Fetch on-demand pricing from Azure Retail Prices API."""
    if not sku:
        return 0.0
    
    cache_key = f"az_price:{location}:{service_family}:{sku}"
    cached = _get_cached(cache_key, ttl_seconds=3600)  # 1 hour cache
    if cached is not None:
        return cached

    try:
        # Build OData filter
        # e.g. serviceFamily eq 'Compute' and armRegionName eq 'centralindia' and armSkuName eq 'Standard_D2s_v3'
        currency = "USD"
        
        # Clean up sku for query (AKS passes Standard_DS2_v2, SQL passes Standard_B1ms, Storage passes Standard_LRS)
        query_sku = sku
        if service_family == 'Storage':
            # Storage SKUs often need specific matching, fallback to defaults if API fails
            pass
            
        filters = [
            f"serviceFamily eq '{service_family}'",
            f"armRegionName eq '{location}'",
            f"armSkuName eq '{query_sku}'",
            f"currencyCode eq '{currency}'",
            "type eq 'Consumption'"
        ]
        
        def _fetch_price_with_filters(f_list):
            q = " and ".join(f_list)
            u = f"https://prices.azure.com/api/retail/prices?$filter={urllib.parse.quote(q)}"
            resp = requests.get(u, timeout=10)
            if resp.status_code == 200:
                itms = resp.json().get("Items", [])
                for item in itms:
                    if 'Spot' not in item.get('meterName', '') and 'Low Priority' not in item.get('meterName', ''):
                        hp = item.get("retailPrice", 0.0)
                        if hp > 0:
                            return hp * 730
            return 0.0

        price = _fetch_price_with_filters(filters)
        if price == 0.0 and service_family:
            # Fallback: query without serviceFamily filter
            fallback_filters = [f for f in filters if not f.startswith("serviceFamily")]
            price = _fetch_price_with_filters(fallback_filters)

        _set_cached(cache_key, price)
        return price
        
    except Exception as e:
        logger.warning(f"Azure Retail Prices API error for {sku}: {e}")
        return 0.0

# ─── Azure Advisor Recommendations ──────────────────────────────────────────

def get_azure_advisor_recommendations(subscription_id: str) -> dict:
    """
    Fetch cost recommendations from Azure Advisor via CLI.
    Returns mapping of Resource ID -> Recommendation
    """
    cache_key = f"az_advisor:{subscription_id}"
    cached = _get_cached(cache_key, ttl_seconds=1800)
    if cached is not None:
        return cached

    recs = {}
    try:
        # Query Azure Advisor for Cost recommendations
        result = subprocess.run(
            ['az', 'advisor', 'recommendation', 'list', '--category', 'Cost', '-o', 'json'],
            capture_output=True,
            text=True
        )
        if result.returncode == 0:
            data = json.loads(result.stdout)
            for item in data:
                resource_id = item.get("resourceMetadata", {}).get("resourceId", "")
                if not resource_id:
                    continue
                
                impact = item.get("impact", "Low")
                short_desc = item.get("shortDescription", {}).get("problem", "Optimize cost")
                
                # Extract potential savings if available in extended properties
                savings = 0.0
                ext_props = item.get("extendedProperties", {})
                if "savingsAmount" in ext_props:
                    savings = float(ext_props["savingsAmount"])
                elif "annualSavingsAmount" in ext_props:
                    savings = float(ext_props["annualSavingsAmount"]) / 12
                
                recs[resource_id] = {
                    "finding": "OVER_PROVISIONED" if savings > 0 else "NOT_OPTIMIZED",
                    "description": short_desc,
                    "estimated_savings": savings,
                    "impact": impact
                }
                
        _set_cached(cache_key, recs)
        return recs
    except Exception as e:
        logger.error(f"Azure Advisor error: {e}")
        return {}


# ─── Main Enrichment Function ───────────────────────────────────────────────

def estimate_actual_cost(resource: dict) -> float:
    """Estimate actual monthly cost by querying the Retail Prices API."""
    resource_type = resource.get("resource_type", "")
    sku = resource.get("sku", "")
    location = resource.get("location", "")
    
    if not sku or not location:
        return 0.0

    service_family = "Compute"
    if resource_type == "PostgreSQL Server":
        service_family = "Databases"
    elif resource_type == "Storage Account":
        service_family = "Storage"
        
    price = get_azure_sku_price(sku, location, service_family)
    
    # Fallback estimates if API returns 0
    if price == 0.0:
        if resource_type == "Virtual Machine" or resource_type == "AKS Cluster":
            price = 50.0  # Generic fallback for compute
        elif resource_type == "PostgreSQL Server":
            price = 120.0
        elif resource_type == "Storage Account":
            price = 20.0
        elif resource_type == "Application Gateway":
            price = 200.0
            
    return price


def enrich_resources(resources: list[dict], region: str, subscription_id: str) -> list[dict]:
    """
    Enrich scanned Azure resources with:
    1. Actual cost estimation from Retail Prices API
    2. Azure Advisor rightsizing recommendations
    """
    advisor_recs = get_azure_advisor_recommendations(subscription_id)

    for resource in resources:
        resource_id = resource.get("resource_id", "")
        
        # ── 1. Actual Cost Estimation ──
        actual_cost = estimate_actual_cost(resource)
        if actual_cost > 0:
            resource["actual_monthly_cost"] = round(actual_cost, 2)
            resource["cost_source"] = "Azure Retail Prices"
        else:
            resource["actual_monthly_cost"] = None
            resource["cost_source"] = "estimated"

        # ── 2. Azure Advisor ──
        if resource_id and resource_id in advisor_recs:
            rec = advisor_recs[resource_id]
            resource["optimizer_finding"] = rec["finding"]
            resource["optimizer_recommended_sku"] = "See Azure Advisor"
            resource["optimizer_estimated_savings"] = round(rec["estimated_savings"], 2)
            resource["optimizer_confidence"] = "Azure Advisor"
        else:
            resource["optimizer_finding"] = None
            resource["optimizer_recommended_sku"] = None
            resource["optimizer_estimated_savings"] = None

    return resources
