import os
from google.auth import default
from google.auth.exceptions import DefaultCredentialsError
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

class GCPCredentialsError(Exception):
    pass

class GCPRegionError(Exception):
    pass

class GCPScannerError(Exception):
    pass

def get_project_id():
    try:
        credentials, default_project_id = default()
        project_id = os.environ.get("GOOGLE_CLOUD_PROJECT")
        if not project_id:
            project_id = default_project_id
        if not project_id:
            raise GCPCredentialsError("Could not determine GCP Project ID. Set GOOGLE_CLOUD_PROJECT.")
        return credentials, project_id
    except DefaultCredentialsError as e:
        raise GCPCredentialsError(f"GCP credentials not found: {e}")

def list_regions() -> list[dict]:
    """List available GCP compute regions."""
    try:
        credentials, project_id = get_project_id()
        compute = build('compute', 'v1', credentials=credentials)
        request = compute.regions().list(project=project_id)
        response = request.execute()
        regions = response.get('items', [])
        return [
            {
                "region_name": r["name"],
                "endpoint": r["selfLink"],
            }
            for r in regions
        ]
    except GCPCredentialsError:
        raise
    except Exception as e:
        raise GCPScannerError(f"Failed to list GCP regions: {e}")

def scan_gce_instances(project_id, region, credentials) -> list[dict]:
    compute = build('compute', 'v1', credentials=credentials)
    resources = []
    try:
        # Get zones for the region
        region_info = compute.regions().get(project=project_id, region=region).execute()
        zones = [z.split('/')[-1] for z in region_info.get('zones', [])]
        
        for zone in zones:
            request = compute.instances().list(project=project_id, zone=zone)
            while request is not None:
                response = request.execute()
                for inst in response.get('items', []):
                    machine_type = inst.get('machineType', '').split('/')[-1]
                    state = inst.get('status', 'UNKNOWN')
                    resources.append({
                        "resource_type": "GCE Instance",
                        "resource_id": str(inst.get('id')),
                        "name": inst.get('name'),
                        "location": zone,
                        "sku": machine_type,
                        "state": state,
                        "tags": inst.get('labels', {}),
                    })
                request = compute.instances().list_next(previous_request=request, previous_response=response)
    except Exception as e:
        raise GCPScannerError(f"Failed to scan GCE instances: {e}")
    return resources

def scan_gke_clusters(project_id, region, credentials) -> list[dict]:
    container = build('container', 'v1', credentials=credentials)
    resources = []
    try:
        # Use locations/- to list clusters across all regions and zones in the project
        parent = f"projects/{project_id}/locations/-"
        request = container.projects().locations().clusters().list(parent=parent)
        response = request.execute()
        for cluster in response.get('clusters', []):
            loc = cluster.get('location', '')
            # Match if the cluster is in the region (regional) or in a zone of that region (zonal)
            if loc == region or loc.startswith(f"{region}-"):
                resources.append({
                    "resource_type": "GKE Cluster",
                    "resource_id": cluster.get('name'),
                    "name": cluster.get('name'),
                    "location": loc,
                    "sku": "Standard",
                    "state": cluster.get('status', 'UNKNOWN'),
                    "tags": cluster.get('resourceLabels', {}),
                })
    except Exception as e:
        raise GCPScannerError(f"Failed to scan GKE clusters: {e}")
    return resources

def scan_cloud_sql(project_id, region, credentials) -> list[dict]:
    sql = build('sqladmin', 'v1beta4', credentials=credentials)
    resources = []
    try:
        request = sql.instances().list(project=project_id)
        while request is not None:
            response = request.execute()
            for inst in response.get('items', []):
                if inst.get('region') == region:
                    resources.append({
                        "resource_type": "Cloud SQL",
                        "resource_id": inst.get('name'),
                        "name": inst.get('name'),
                        "location": inst.get('region'),
                        "sku": inst.get('settings', {}).get('tier'),
                        "state": inst.get('state', 'UNKNOWN'),
                        "tags": inst.get('settings', {}).get('userLabels', {}),
                    })
            request = sql.instances().list_next(previous_request=request, previous_response=response)
    except Exception as e:
        raise GCPScannerError(f"Failed to scan Cloud SQL: {e}")
    return resources

def scan_cloud_storage(project_id, region, credentials) -> list[dict]:
    storage = build('storage', 'v1', credentials=credentials)
    resources = []
    try:
        request = storage.buckets().list(project=project_id)
        while request is not None:
            response = request.execute()
            for bucket in response.get('items', []):
                loc = bucket.get('location', '').lower()
                # Bucket locations can be multi-region (e.g. US), so we match roughly or just include it if it matches the region
                if loc == region.lower() or region.lower().startswith(loc):
                    resources.append({
                        "resource_type": "Cloud Storage Bucket",
                        "resource_id": bucket.get('name'),
                        "name": bucket.get('name'),
                        "location": loc,
                        "sku": bucket.get('storageClass'),
                        "state": "ACTIVE",
                        "tags": bucket.get('labels', {}),
                    })
            request = storage.buckets().list_next(previous_request=request, previous_response=response)
    except Exception as e:
        raise GCPScannerError(f"Failed to scan Cloud Storage: {e}")
    return resources

def scan_all_resources(region: str) -> dict:
    credentials, project_id = get_project_id()
    
    all_resources = []
    scan_errors = []
    
    scanners = [
        ("GCE Instances", scan_gce_instances),
        ("GKE Clusters", scan_gke_clusters),
        ("Cloud SQL", scan_cloud_sql),
        ("Cloud Storage", scan_cloud_storage),
    ]
    
    for scanner_name, scanner_fn in scanners:
        try:
            resources = scanner_fn(project_id, region, credentials)
            all_resources.extend(resources)
        except Exception as e:
            scan_errors.append({
                "scanner": scanner_name,
                "error": str(e),
            })

    # ── Enrich with real-time cost data (Cloud Monitoring + Recommender) ──
    try:
        from services.gcp.cost_enricher import enrich_resources
        all_resources = enrich_resources(all_resources, region)
    except Exception as e:
        scan_errors.append({
            "scanner": "GCP Cost Enricher",
            "error": str(e),
        })

    resource_summary = {}
    for r in all_resources:
        rtype = r["resource_type"]
        resource_summary[rtype] = resource_summary.get(rtype, 0) + 1
        
    return {
        "region": region,
        "account_id": project_id,
        "total_resources": len(all_resources),
        "resources": all_resources,
        "resource_summary": resource_summary,
        "scan_errors": scan_errors,
    }

