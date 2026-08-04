import boto3
import json

pricing = boto3.client('pricing', region_name='us-east-1')

def get_rds_price(sku):
    response = pricing.get_products(
        ServiceCode='AmazonRDS',
        Filters=[
            {'Type': 'TERM_MATCH', 'Field': 'instanceType', 'Value': sku},
            {'Type': 'TERM_MATCH', 'Field': 'databaseEngine', 'Value': 'PostgreSQL'},
            {'Type': 'TERM_MATCH', 'Field': 'deploymentOption', 'Value': 'Single-AZ'},
            {'Type': 'TERM_MATCH', 'Field': 'regionCode', 'Value': 'us-east-1'}
        ],
        MaxResults=1
    )
    if not response.get('PriceList'):
        print(f"No price found for {sku}")
        return
    item = json.loads(response['PriceList'][0])
    terms = item.get('terms', {}).get('OnDemand', {})
    if not terms:
        print("no ondemand")
        return
    term_id = list(terms.keys())[0]
    price_dims = terms[term_id]['priceDimensions']
    dim_id = list(price_dims.keys())[0]
    rate = float(price_dims[dim_id]['pricePerUnit']['USD'])
    print(f"SKU: {sku}, Rate: {rate}/hr, Monthly: {rate * 730}/mo")

get_rds_price('db.t3.micro')
get_rds_price('db.m5.large')
