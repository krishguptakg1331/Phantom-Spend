from google.auth import default
from googleapiclient.discovery import build
import json

def fetch_common_prices():
    credentials, _ = default()
    billing = build('cloudbilling', 'v1', credentials=credentials)
    
    # We want Compute Engine (service ID: 6F81-5844-456A)
    req = billing.services().skus().list(parent='services/6F81-5844-456A', pageSize=5000)
    prices = {}
    
    target_skus = ['e2-micro', 'e2-small', 'e2-medium', 'e2-standard-2', 'e2-standard-4', 'e2-standard-8']
    
    pages = 0
    while req and pages < 10:
        res = req.execute()
        skus = res.get('skus', [])
        for sku in skus:
            desc = sku.get('description', '')
            # We want on-demand CPU/RAM in us-central1 (or just standard instances if they have a single SKU)
            # Actually, GCP prices by CPU and RAM separately. But there are pre-defined instance SKUs?
            # E2 predefined instance core/ram are priced separately.
            # But wait, does Google have a single SKU for "e2-standard-2"?
            # Let's print out if we find "e2-standard-2" in the description.
            if 'e2-standard-2' in desc.lower():
                print(desc)
        req = billing.services().skus().list_next(previous_request=req, previous_response=res)
        pages += 1

fetch_common_prices()
