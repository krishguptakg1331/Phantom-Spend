import boto3
import json

pricing = boto3.client('pricing', region_name='us-east-1')

def query(service, location, family):
    response = pricing.get_products(
        ServiceCode=service,
        Filters=[
            {'Type': 'TERM_MATCH', 'Field': 'location', 'Value': location},
            {'Type': 'TERM_MATCH', 'Field': 'productFamily', 'Value': family}
        ],
        MaxResults=5
    )
    if response.get('PriceList'):
        for p in response['PriceList']:
            item = json.loads(p)
            print(item['product'].get('productFamily'), item['product'].get('attributes'))
            
            terms = item.get('terms', {}).get('OnDemand', {})
            if terms:
                term_id = list(terms.keys())[0]
                price_dims = terms[term_id]['priceDimensions']
                dim_id = list(price_dims.keys())[0]
                rate = float(price_dims[dim_id]['pricePerUnit']['USD'])
                print(f"Rate: {rate}")

print("--- AWSElasticLoadBalancing ---")
query('AWSElasticLoadBalancing', 'US East (N. Virginia)', 'Load Balancer-Application')

print("--- AmazonEC2 EIP ---")
query('AmazonEC2', 'US East (N. Virginia)', 'IP Address')

