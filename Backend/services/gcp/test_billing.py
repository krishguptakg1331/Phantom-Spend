from google.auth import default
from googleapiclient.discovery import build

def get_gcp_price(sku_name: str, region: str = "us-central1") -> float:
    credentials, _ = default()
    billing = build('cloudbilling', 'v1', credentials=credentials)
    
    # We want Compute Engine (service ID: 6F81-5844-456A)
    # This might take a while to paginate...
    # For a quick implementation, we can fetch all and cache, or we can just hardcode the known prices if it's too slow.
    # Let's see how long it takes to fetch one page.
    pass

