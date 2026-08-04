###############################################################################
# Azure Scanner — Phantom Spend
#
# Scans Azure resources using the az CLI.
###############################################################################

import subprocess
import json
import logging

logger = logging.getLogger(__name__)

class AzureScannerError(Exception):
    pass

def list_regions() -> list[dict]:
    try:
        result = subprocess.run(
            ['az', 'account', 'list-locations', '--query', '[].{region_name:name, endpoint:displayName}', '-o', 'json'],
            capture_output=True,
            text=True,
            check=True
        )
        return json.loads(result.stdout)
    except Exception as e:
        logger.warning(f"Failed to list Azure regions: {e}")
        return [
            {"region_name": "centralindia", "endpoint": "Central India"},
            {"region_name": "eastus", "endpoint": "East US"}
        ]

def _run_az_cmd(cmd_args: list[str]) -> list:
    """Helper to run any az cli command returning json."""
    try:
        result = subprocess.run(
            cmd_args,
            capture_output=True,
            text=True,
            check=True
        )
        return json.loads(result.stdout)
    except subprocess.CalledProcessError as e:
        logger.error(f"az cli error: {e.stderr}")
        raise AzureScannerError(f"Azure CLI command failed: {e.stderr}")
    except Exception as e:
        raise AzureScannerError(f"Failed to execute Azure CLI: {e}")

def scan_vms(region: str) -> list[dict]:
    query = f"[].{{id:id, name:name, location:location, sku:hardwareProfile.vmSize, state:extended.instanceView.powerState.code}}"
    vms = _run_az_cmd(['az', 'vm', 'list', '--query', query, '-o', 'json'])
    resources = []
    for vm in vms:
        if vm.get("location", "").replace(" ", "").lower() != region.replace(" ", "").lower():
            continue
        resources.append({
            "resource_type": "Virtual Machine",
            "resource_id": vm.get("id"),
            "name": vm.get("name"),
            "location": vm.get("location"),
            "sku": vm.get("sku"),
            "state": vm.get("state", "Running"),
        })
    return resources

def scan_aks(region: str) -> list[dict]:
    query = f"[].{{id:id, name:name, location:location, sku:agentPoolProfiles[0].vmSize, state:provisioningState}}"
    clusters = _run_az_cmd(['az', 'aks', 'list', '--query', query, '-o', 'json'])
    resources = []
    for cluster in clusters:
        if cluster.get("location", "").replace(" ", "").lower() != region.replace(" ", "").lower():
            continue
        resources.append({
            "resource_type": "AKS Cluster",
            "resource_id": cluster.get("id"),
            "name": cluster.get("name"),
            "location": cluster.get("location"),
            "sku": cluster.get("sku", "Standard_DS2_v2"),
            "state": cluster.get("state", "Succeeded"),
        })
    return resources

def scan_sql(region: str) -> list[dict]:
    query = f"[].{{id:id, name:name, location:location, sku:sku.name, tier:sku.tier, state:state}}"
    dbs = _run_az_cmd(['az', 'postgres', 'flexible-server', 'list', '--query', query, '-o', 'json'])
    resources = []
    for db in dbs:
        if db.get("location", "").replace(" ", "").lower() != region.replace(" ", "").lower():
            continue
        resources.append({
            "resource_type": "PostgreSQL Server",
            "resource_id": db.get("id"),
            "name": db.get("name"),
            "location": db.get("location"),
            "sku": db.get("sku"),
            "state": db.get("state", "Ready"),
        })
    return resources

def scan_storage(region: str) -> list[dict]:
    query = f"[].{{id:id, name:name, location:location, sku:sku.name}}"
    accounts = _run_az_cmd(['az', 'storage', 'account', 'list', '--query', query, '-o', 'json'])
    resources = []
    for acc in accounts:
        if acc.get("location", "").replace(" ", "").lower() != region.replace(" ", "").lower():
            continue
        resources.append({
            "resource_type": "Storage Account",
            "resource_id": acc.get("id"),
            "name": acc.get("name"),
            "location": acc.get("location"),
            "sku": acc.get("sku"),
            "state": "Active",
        })
    return resources

def scan_appgw(region: str) -> list[dict]:
    query = f"[].{{id:id, name:name, location:location, sku:sku.name}}"
    gws = _run_az_cmd(['az', 'network', 'application-gateway', 'list', '--query', query, '-o', 'json'])
    resources = []
    for gw in gws:
        if gw.get("location", "").replace(" ", "").lower() != region.replace(" ", "").lower():
            continue
        resources.append({
            "resource_type": "Application Gateway",
            "resource_id": gw.get("id"),
            "name": gw.get("name"),
            "location": gw.get("location"),
            "sku": gw.get("sku"),
            "state": "Active",
        })
    return resources

def scan_all_resources(region: str) -> dict:
    all_resources = []
    scan_errors = []
    
    # Get Subscription ID
    try:
        sub_info = subprocess.run(['az', 'account', 'show', '--query', 'id', '-o', 'tsv'], capture_output=True, text=True, check=True)
        account_id = sub_info.stdout.strip()
    except Exception:
        account_id = "unknown-subscription"

    scanners = [
        ("Virtual Machines", scan_vms),
        ("AKS Clusters", scan_aks),
        ("PostgreSQL Servers", scan_sql),
        ("Storage Accounts", scan_storage),
        ("Application Gateways", scan_appgw),
    ]

    for scanner_name, scanner_fn in scanners:
        try:
            resources = scanner_fn(region)
            all_resources.extend(resources)
        except Exception as e:
            scan_errors.append({
                "scanner": scanner_name,
                "error": str(e)
            })

    # ── Enrich with real-time cost data ──
    try:
        from services.azure.cost_enricher import enrich_resources
        all_resources = enrich_resources(all_resources, region, account_id)
    except Exception as e:
        scan_errors.append({
            "scanner": "Azure Cost Enricher",
            "error": str(e),
        })

    resource_summary = {}
    for r in all_resources:
        rtype = r["resource_type"]
        resource_summary[rtype] = resource_summary.get(rtype, 0) + 1

    return {
        "region": region,
        "account_id": account_id,
        "total_resources": len(all_resources),
        "resources": all_resources,
        "resource_summary": resource_summary,
        "scan_errors": scan_errors,
    }
