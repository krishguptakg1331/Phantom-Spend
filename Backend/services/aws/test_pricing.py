import boto3
import json

pricing = boto3.client('pricing', region_name='us-east-1')

def get_price(sku):
    response = pricing.get_products(
        ServiceCode='AmazonEC2',
        Filters=[
            {'Type': 'TERM_MATCH', 'Field': 'instanceType', 'Value': sku},
            {'Type': 'TERM_MATCH', 'Field': 'operatingSystem', 'Value': 'Linux'},
            {'Type': 'TERM_MATCH', 'Field': 'preInstalledSw', 'Value': 'NA'},
            {'Type': 'TERM_MATCH', 'Field': 'tenancy', 'Value': 'Shared'},
            {'Type': 'TERM_MATCH', 'Field': 'capacitystatus', 'Value': 'Used'},
            {'Type': 'TERM_MATCH', 'Field': 'regionCode', 'Value': 'us-east-1'}
        ],
        MaxResults=1
    )
    if not response.get('PriceList'):
        print(f"No price found for {sku}")
        return
    item = json.loads(response['PriceList'][0])
    terms = item.get('terms', {}).get('OnDemand', {})
    term_id = list(terms.keys())[0]
    price_dims = terms[term_id]['priceDimensions']
    dim_id = list(price_dims.keys())[0]
    rate = float(price_dims[dim_id]['pricePerUnit']['USD'])
    print(f"SKU: {sku}, Rate: {rate}/hr, Monthly: {rate * 730}/mo")

get_price('t3.micro')
get_price('t2.micro')
