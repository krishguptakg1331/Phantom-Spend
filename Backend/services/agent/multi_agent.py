###############################################################################
# Multi-Agent Cost Analyzer — Phantom Spend
#
# Implements the advanced Agentic AI workflow described in the pitch:
# 1. Data Engineer Agent: Identifies waste.
# 2. Python Deterministic Engine: Calculates exact math (simulating APIs).
# 3. DevOps Risk Agent: Assesses risks of the proposed changes.
# 4. Reviewer Agent: Compiles the final report ensuring no hallucinations.
###############################################################################

import os
import json
import re
import json_repair
from google import genai
from google.genai import types
# from groq import Groq
from dotenv import load_dotenv

env_path = os.path.join(os.path.dirname(__file__), '../../.env')
load_dotenv(dotenv_path=env_path)

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.6-flash")
# GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
# GROQ_MODEL = os.getenv("GROQ_MODEL", "llama-3.1-8b-instant")
# if GROQ_MODEL in ("mixtral-8x7b-32768", "llama3-8b-8192", "llama-3.3-70b-versatile"):
#     GROQ_MODEL = "llama-3.1-8b-instant"
GCP_BILLING_API_KEY = os.getenv("GCP_BILLING_API_KEY", "")

def clean_json_response(text: str) -> str:
    text = text.strip()
    match = re.search(r'```(?:json)?\s*(.*?)\s*```', text, re.DOTALL | re.IGNORECASE)
    if match:
        text = match.group(1)
        
    start_obj = text.find('{')
    start_arr = text.find('[')
    start = start_obj
    if start == -1 or (start_arr != -1 and start_arr < start):
        start = start_arr
        
    if start != -1:
        stack = []
        end = -1
        in_string = False
        escape = False
        for i, char in enumerate(text[start:]):
            if escape:
                escape = False
                continue
            if char == '\\':
                escape = True
                continue
            if char == '"':
                in_string = not in_string
                continue
                
            if not in_string:
                if char in '{[':
                    stack.append(char)
                elif char in '}]':
                    if stack:
                        last = stack[-1]
                        if (char == '}' and last == '{') or (char == ']' and last == '['):
                            stack.pop()
                            if not stack:
                                end = start + i
                                break
        if end != -1:
            text = text[start:end+1]
            
    # Remove trailing commas
    text = re.sub(r',\s*([\]}])', r'\1', text)
    return text.strip()

class AIAnalyzerError(Exception):
    """Raised when the AI analysis fails."""
    pass

import boto3
from functools import lru_cache
import asyncio
import logging

pricing_client = boto3.client('pricing', region_name='us-east-1')

EBS_COST_PER_GB = {"gp2": 0.10, "gp3": 0.08, "standard": 0.05}
EIP_COST = 3.60
ALB_COST = 16.20

@lru_cache(maxsize=128)
def _fetch_aws_price_sync(resource_type: str, sku: str) -> float:
    """Synchronously fetch real-time on-demand monthly price from AWS Pricing API."""
    try:
        if resource_type == "EC2 Instance":
            response = pricing_client.get_products(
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
        elif resource_type == "RDS Instance":
            response = pricing_client.get_products(
                ServiceCode='AmazonRDS',
                Filters=[
                    {'Type': 'TERM_MATCH', 'Field': 'instanceType', 'Value': sku},
                    {'Type': 'TERM_MATCH', 'Field': 'databaseEngine', 'Value': 'PostgreSQL'},
                    {'Type': 'TERM_MATCH', 'Field': 'deploymentOption', 'Value': 'Single-AZ'},
                    {'Type': 'TERM_MATCH', 'Field': 'regionCode', 'Value': 'us-east-1'}
                ],
                MaxResults=1
            )
        elif resource_type == "EBS Volume":
            response = pricing_client.get_products(
                ServiceCode='AmazonEC2',
                Filters=[
                    {'Type': 'TERM_MATCH', 'Field': 'productFamily', 'Value': 'Storage'},
                    {'Type': 'TERM_MATCH', 'Field': 'volumeApiName', 'Value': sku},
                    {'Type': 'TERM_MATCH', 'Field': 'regionCode', 'Value': 'us-east-1'}
                ],
                MaxResults=1
            )
        else:
            return 0.0

        if not response.get('PriceList'):
            logging.warning(f"Pricing API: No price found for {sku} ({resource_type})")
            return 0.0
            
        item = json.loads(response['PriceList'][0])
        terms = item.get('terms', {}).get('OnDemand', {})
        if not terms:
            return 0.0
            
        term_id = list(terms.keys())[0]
        price_dims = terms[term_id].get('priceDimensions', {})
        dim_id = list(price_dims.keys())[0]
        
        hourly_rate = float(price_dims[dim_id].get('pricePerUnit', {}).get('USD', 0.0))
        
        if resource_type == "EBS Volume":
            return hourly_rate # EBS is returned as price per GB-Month directly
        return hourly_rate * 730
        
    except Exception as e:
        logging.error(f"Pricing API Error for {sku}: {e}")
        return 0.0

import requests

_GCP_PRICE_CACHE = {}

def _fetch_gcp_price_realtime(sku: str, resource_type: str) -> float:
    """Fetches real-time price from Google Cloud Billing Catalog API."""
    if not GCP_BILLING_API_KEY:
        return 0.0
        
    sku_lower = sku.lower()
    if sku_lower in _GCP_PRICE_CACHE:
        return _GCP_PRICE_CACHE[sku_lower]
    
    # Select service ID based on resource type
    service_id = "6F81-5844-456A" # Compute Engine default
    if resource_type == "Cloud SQL":
        service_id = "9662-B51E-5089"
    elif resource_type == "Cloud Storage Bucket":
        service_id = "95FF-2EF5-5EA1"
        
    url = f"https://cloudbilling.googleapis.com/v1/services/{service_id}/skus?key={GCP_BILLING_API_KEY}"
    
    core_price = 0.0
    ram_price = 0.0
    medium_price = 0.0
    sql_micro_price = 0.0
    storage_price = 0.0
    
    # Use a session to reuse the SSL connection and drastically speed up pagination
    session = requests.Session()
    # Suppress insecure request warnings if verify=False is used
    import urllib3
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
    
    pages = 0
    # Fetch up to 20 pages to find pricing
    while url and pages < 20:
        try:
            res = session.get(url, verify=False, timeout=10).json()
            skus = res.get('skus', [])
            for s in skus:
                desc = s.get('description', '').lower()
                usage = s.get('category', {}).get('usageType')
                if usage != 'OnDemand':
                    continue
                    
                if desc == 'e2 instance core running in americas':
                    rates = s.get('pricingInfo', [{}])[0].get('pricingExpression', {}).get('tieredRates', [{}])
                    core_price = rates[0].get('unitPrice', {}).get('nanos', 0) / 1e9
                elif desc == 'e2 instance ram running in americas':
                    rates = s.get('pricingInfo', [{}])[0].get('pricingExpression', {}).get('tieredRates', [{}])
                    ram_price = rates[0].get('unitPrice', {}).get('nanos', 0) / 1e9
                elif desc == 'e2 medium instance running in americas':
                    rates = s.get('pricingInfo', [{}])[0].get('pricingExpression', {}).get('tieredRates', [{}])
                    medium_price = rates[0].get('unitPrice', {}).get('nanos', 0) / 1e9
                elif desc == 'cloud sql for postgresql: zonal - micro instance in americas':
                    rates = s.get('pricingInfo', [{}])[0].get('pricingExpression', {}).get('tieredRates', [{}])
                    sql_micro_price = rates[0].get('unitPrice', {}).get('nanos', 0) / 1e9
                elif desc == 'standard storage us regional':
                    rates = s.get('pricingInfo', [{}])[0].get('pricingExpression', {}).get('tieredRates', [{}])
                    storage_price = rates[-1].get('unitPrice', {}).get('nanos', 0) / 1e9
            
            if (core_price and ram_price and medium_price) or sql_micro_price or storage_price:
                break
                
            next_token = res.get('nextPageToken')
            if next_token:
                url = f"https://cloudbilling.googleapis.com/v1/services/{service_id}/skus?key={GCP_BILLING_API_KEY}&pageToken={next_token}"
            else:
                break
            pages += 1
        except Exception as e:
            logging.error(f"GCP Billing API Error: {e}")
            break
            
    # Calculate costs and populate cache
    if medium_price:
        _GCP_PRICE_CACHE["e2-medium"] = medium_price * 730
    if core_price and ram_price:
        _GCP_PRICE_CACHE["e2-standard-2"] = ((core_price * 2) + (ram_price * 8)) * 730
        _GCP_PRICE_CACHE["e2-standard-4"] = ((core_price * 4) + (ram_price * 16)) * 730
        _GCP_PRICE_CACHE["e2-standard-8"] = ((core_price * 8) + (ram_price * 32)) * 730
    if sql_micro_price:
        _GCP_PRICE_CACHE["db-f1-micro"] = sql_micro_price * 730
    if storage_price:
        _GCP_PRICE_CACHE["standard"] = storage_price # per GB cost
    
    return _GCP_PRICE_CACHE.get(sku_lower, 0.0)

def _fetch_gcp_price_sync(resource_type: str, sku: str, resource_name: str = "") -> float:
    """Fetches real-time on-demand monthly price from GCP Pricing Catalog API."""
    sku_lower = sku.lower() if sku else ""
    
    # Strictly fetch real-time pricing from API
    cost = 0.0
    if GCP_BILLING_API_KEY:
        cost = _fetch_gcp_price_realtime(sku_lower, resource_type)
    
    # In GCP, GKE clusters have a flat management fee of $0.10/hour (~$73/mo) per cluster
    if resource_type == "GKE Cluster" or (resource_type == "GCE Instance" and "gke" in resource_name.lower()):
        cost += 73.00
        
    return cost


from pydantic import BaseModel, Field

class DataEngineerAction(BaseModel):
    resource_id: str
    resource_name: str = ""
    resource_type: str
    action: str = Field(description="'delete', 'downsize', 'release', or 'optimal'")
    current_sku: str = ""
    proposed_sku: str = ""
    size_gb: int = 0

class DevOpsRiskAction(BaseModel):
    resource_id: str
    risk_level: str = Field(description="'high', 'medium', or 'low'")
    risk_explanation: str

class FinalIssue(BaseModel):
    title: str
    severity: str
    resource_type: str
    resource_id: str
    resource_name: str
    estimated_monthly_savings: float
    current_sku: str = ""
    proposed_sku: str = ""
    current_cost: float = 0.0
    proposed_cost: float = 0.0
    explanation: str
    fix_command: str

class FinalReport(BaseModel):
    summary: str
    total_estimated_monthly_savings: float
    issues: list[FinalIssue]
    recommendations: list[str]

def _get_exact_costs(action: str, current_sku: str, new_sku: str, resource_type: str, size_gb: int = 0, resource_name: str = "", region: str = "eastus") -> tuple[float, float, float]:
    """Deterministic math engine using real-time API pricing."""
    try:
        size_gb = int(float(size_gb)) if size_gb else 0
    except (ValueError, TypeError):
        size_gb = 0
        
    current_cost = 0.0
    proposed_cost = 0.0
    
    if resource_type == "EC2 Instance" or resource_type == "RDS Instance":
        current_cost = _fetch_aws_price_sync(resource_type, current_sku)
    elif resource_type in ("GCE Instance", "GKE Cluster", "Cloud SQL"):
        current_cost = _fetch_gcp_price_sync(resource_type, current_sku, resource_name)
    elif resource_type in ("Virtual Machine", "AKS Cluster", "PostgreSQL Server", "Application Gateway"):
        from services.azure.cost_enricher import get_azure_sku_price
        family = "Databases" if resource_type == "PostgreSQL Server" else "Compute"
        current_cost = get_azure_sku_price(current_sku, region, family)
        if current_cost == 0: current_cost = 50.0  # fallback
    elif resource_type in ("EBS Volume", "Cloud Storage Bucket", "Storage Account"):
        if resource_type == "EBS Volume":
            unit_cost = _fetch_aws_price_sync(resource_type, current_sku)
        elif resource_type == "Cloud Storage Bucket":
            unit_cost = _fetch_gcp_price_sync(resource_type, current_sku, resource_name)
        else: # Storage Account
            from services.azure.cost_enricher import get_azure_sku_price
            unit_cost = get_azure_sku_price(current_sku, region, "Storage") / 1000.0 # roughly per GB
            if unit_cost == 0: unit_cost = 0.02
        
        # Fix size_gb = 0 for standard buckets by providing a default size if 0
        if resource_type in ("Cloud Storage Bucket", "Storage Account") and size_gb == 0:
            size_gb = 100 # assuming 100GB as baseline
        current_cost = size_gb * unit_cost
    elif resource_type == "Elastic IP":
        current_cost = EIP_COST
    elif "Load Balancer" in resource_type:
        current_cost = ALB_COST

    if action == "delete" or action == "release":
        proposed_cost = 0.0
    elif action == "downsize":
        if resource_type in ("EBS Volume", "Cloud Storage Bucket", "Storage Account"):
            if resource_type == "EBS Volume":
                unit_cost = _fetch_aws_price_sync(resource_type, new_sku)
            elif resource_type == "Cloud Storage Bucket":
                unit_cost = _fetch_gcp_price_sync(resource_type, new_sku, resource_name)
            else:
                from services.azure.cost_enricher import get_azure_sku_price
                unit_cost = get_azure_sku_price(new_sku, region, "Storage") / 1000.0
                if unit_cost == 0: unit_cost = 0.02
                
            if resource_type in ("Cloud Storage Bucket", "Storage Account") and size_gb == 0:
                size_gb = 100
            proposed_cost = size_gb * unit_cost
        elif resource_type in ("GCE Instance", "GKE Cluster", "Cloud SQL"):
            proposed_cost = _fetch_gcp_price_sync(resource_type, new_sku, resource_name)
        elif resource_type in ("Virtual Machine", "AKS Cluster", "PostgreSQL Server", "Application Gateway"):
            from services.azure.cost_enricher import get_azure_sku_price
            family = "Databases" if resource_type == "PostgreSQL Server" else "Compute"
            proposed_cost = get_azure_sku_price(new_sku, region, family)
            if proposed_cost == 0: proposed_cost = 50.0
        else:
            proposed_cost = _fetch_aws_price_sync(resource_type, new_sku)
    else: # optimal
        proposed_cost = current_cost
        
    savings = max(0.0, current_cost - proposed_cost)
    return current_cost, proposed_cost, savings

async def gemini_chat(client, model, system_prompt: str, user_prompt: str, temperature: float = 0.1, retries: int = 3, delay: int = 3) -> str:
    """Call Gemini chat completions with JSON mode + retry logic."""
    for attempt in range(retries):
        try:
            response = await asyncio.to_thread(
                client.models.generate_content,
                model=model,
                contents=user_prompt,
                config=types.GenerateContentConfig(
                    system_instruction=system_prompt,
                    temperature=temperature,
                    max_output_tokens=8192,
                    response_mime_type="application/json",
                )
            )
            return response.text
        except Exception as e:
            error_msg = str(e)
            is_transient = any(k in error_msg for k in ["429", "503", "UNAVAILABLE", "rate_limit", "overloaded"])
            if is_transient and attempt < retries - 1:
                wait_time = delay * (2 ** attempt)
                logging.warning(f"Gemini API issue. Retrying in {wait_time}s... (Attempt {attempt+1}/{retries})")
                await asyncio.sleep(wait_time)
                continue
            raise e


async def analyze_resources(scan_result: dict, cost_flags: list[dict] | None = None) -> dict:
    if not GEMINI_API_KEY:
        raise AIAnalyzerError("Gemini API key not configured. Set GEMINI_API_KEY in your .env file.")

    client = genai.Client(api_key=GEMINI_API_KEY)
    
    # ── Prepare rich resource payload for Gemini ──
    resource_payload = []
    for r in scan_result["resources"]:
        resource_payload.append({
            "resource_id": r.get("resource_id"),
            "resource_name": r.get("resource_name", r.get("resource_id", "").split('/')[-1]),
            "resource_type": r.get("resource_type"),
            "sku": r.get("sku"),
            "current_monthly_cost": r.get("actual_monthly_cost"),
            "location": r.get("location"),
            "details": r.get("details", {})
        })
    resource_data = json.dumps(resource_payload, indent=2, default=str)
    
    # ---------------------------------------------------------
    # AGENT 1: Data Engineer (Identifies Waste)
    # ---------------------------------------------------------
    agent1_system = """You are the Data Engineer Agent. You analyze cloud resources (VMs, Databases, AKS Clusters, App Gateways, Storage Accounts, Disks, Public IPs) and identify cost optimization opportunities for EVERY resource.

EVALUATION RULES (BE HIGHLY AGGRESSIVE FOR DEV/SIT ENVIRONMENTS):
1. **Databases**: Downsize 4+ vCPU SKUs (e.g., Standard_D4ds_v5 -> Standard_D2ds_v5, Standard_D4s_v3 -> Standard_D2s_v3).
2. **Virtual Machines**: For DEV/SIT environments, ALWAYS propose downsizing to a burstable or smaller SKU (e.g., Standard_D4s_v3 -> Standard_B2ms, Standard_D2as_v4 -> Standard_B2pts_v2) unless already at minimum.
3. **Application Gateways**: If SKU is WAF_v2 in a non-prod environment, ALWAYS propose downsizing to Standard_v2.
4. **AKS Clusters**: If nodes are 4+ vCPUs (e.g. Standard_D8ads_v5, Standard_DS4_v2), propose downsizing to 2 vCPUs (Standard_D2as_v4 or Standard_DS2_v2).
5. **Storage**: If unattached or oversized, action is "downsize" or "delete".

Respond ONLY with a JSON object: {"resources": [...]}. Each item in the array must contain:
- "resource_id": string (the exact full resource_id provided in the input)
- "resource_name": string
- "resource_type": string (e.g. "Virtual Machine", "PostgreSQL Server", "AKS Cluster", "Application Gateway", "Storage Account", "EBS Volume", etc.)
- "action": string (one of "delete", "downsize", "release", or "optimal")
- "current_sku": string (the exact SKU from input)
- "proposed_sku": string (smaller SKU if downsizing, same as current_sku if optimal/delete)
- "size_gb": integer (for storage/disks, 0 otherwise)"""

    agent1_user = f"""Analyze these cloud resources. For EVERY SINGLE resource in the list, determine if it can be optimized (downsized/deleted/released) or is optimal.

Scanned Resources ({len(resource_payload)} total):
{resource_data}"""

    try:
        resp_1 = await gemini_chat(client, GEMINI_MODEL, agent1_system, agent1_user, temperature=0.1)
        cleaned_resp = clean_json_response(resp_1)
        parsed = json_repair.loads(cleaned_resp)
        identified_issues = parsed.get("resources", parsed) if isinstance(parsed, dict) else parsed
    except Exception as e:
        logging.error(f"Agent 1 Error. Raw response: {resp_1 if 'resp_1' in locals() else 'None'}")
        raise AIAnalyzerError(f"Agent 1 (Data Engineer) failed: {e}")

    # ---------------------------------------------------------
    # PYTHON ENGINE: Deterministic Math
    # ---------------------------------------------------------
    verified_issues = []
    total_savings = 0.0
    for issue in identified_issues:
        action = issue.get("action", "optimal").lower()
        
        c_cost, p_cost, savings = await asyncio.to_thread(
            _get_exact_costs,
            action,
            issue.get("current_sku", ""),
            issue.get("proposed_sku", ""),
            issue.get("resource_type", ""),
            issue.get("size_gb", 0),
            issue.get("resource_name", ""),
            scan_result.get("region", "eastus")
        )
        
        issue["exact_monthly_savings"] = round(savings, 2)
        issue["current_cost"] = round(c_cost, 2)
        issue["proposed_cost"] = round(p_cost, 2)
        verified_issues.append(issue)
        total_savings += savings
            
    if not verified_issues:
        raise AIAnalyzerError("Agent 1 returned an empty list of resources. Something went wrong.")

    # ---------------------------------------------------------
    # AGENT 2: DevOps Risk Agent
    # ---------------------------------------------------------
    agent2_system = """You are the DevOps Site Reliability Engineer (SRE) Risk Agent. You must evaluate cost-saving proposals from a PRODUCTION READINESS perspective, not just cost.

CRITICAL EVALUATION CRITERIA:
1. **Burst Capacity**: Production workloads need 40-60% headroom above average utilization. If a VM runs at 20% avg CPU, peak could hit 80%+ during traffic spikes.
2. **Scaling Lag**: Auto-scaling takes 2-5 minutes. During that window, existing nodes must absorb ALL traffic. Downsizing too aggressively = dropped requests.
3. **Memory Pressure**: Kubernetes pods, Java/Node apps, and databases have MINIMUM memory floors. A Standard_B1s (1 vCPU, 1GB RAM) CANNOT run a production AKS cluster or web app serving 100K+ users.
4. **High Availability**: Production clusters need at minimum 2-3 nodes. Single-node clusters = zero fault tolerance.
5. **Database IOPS**: Downsizing DB storage/compute reduces IOPS, causing query latency spikes under load.
6. **Network Throughput**: Smaller VMs have lower network bandwidth caps, causing bottlenecks at scale.

RISK CLASSIFICATION RULES:
- "high" risk: Downsizing compute (VMs, clusters) to burstable/micro instances (B1s, B1ms, t3.micro, e2-micro) for PRODUCTION workloads. Downsizing databases. Deleting load balancers/gateways.
- "medium" risk: Downsizing from a large SKU to a mid-tier SKU (e.g. D4s_v3 → D2s_v3). Changing storage tiers.
- "low" risk: Optimal resources. Releasing truly unattached disks/IPs. Deleting genuinely idle dev/test resources.

For 'optimal' actions, risk is always 'low'.
Respond ONLY with a JSON object: {"assessments": [...]}
Each object in the array must have:
- "resource_id": string
- "risk_level": one of "high", "medium", "low"
- "risk_explanation": string (MUST explain production impact, expected user capacity, and scaling implications)
- "production_recommendation": string (what the SRE would ACTUALLY recommend instead)"""

    agent2_user = f"""Review these proposed cost-saving actions from an SRE/DevOps production readiness perspective.
Assume this infrastructure serves a production application that could receive 100K+ concurrent users.
Flag ANY downsizing that would compromise availability, latency, or fault tolerance:
{json.dumps(verified_issues, indent=2)}"""

    try:
        resp_2 = await gemini_chat(client, GEMINI_MODEL, agent2_system, agent2_user, temperature=0.2)
        cleaned_resp = clean_json_response(resp_2)
        parsed = json_repair.loads(cleaned_resp)
        risk_assessments = parsed.get("assessments", parsed) if isinstance(parsed, dict) else parsed
    except Exception as e:
        logging.error(f"Agent 2 Error. Raw response: {resp_2 if 'resp_2' in locals() else 'None'}")
        raise AIAnalyzerError(f"Agent 2 (DevOps) failed: {e}")
        
    # Merge risk into issues
    risk_map = {r.get("resource_id"): r for r in risk_assessments}
    for issue in verified_issues:
        risk = risk_map.get(issue["resource_id"], {})
        issue["risk_level"] = risk.get("risk_level", "low")
        issue["risk_explanation"] = risk.get("risk_explanation", "No risk, resource is optimal." if issue.get("action") == "optimal" else "Unknown risk.")
        issue["production_recommendation"] = risk.get("production_recommendation", "")

    # ---------------------------------------------------------
    # AGENT 3: Reviewer Agent (Final JSON Compiler)
    # ---------------------------------------------------------
    agent3_system = """You are the Financial Reviewer Agent. Compile the final cost optimization report.
Respond ONLY with a JSON object matching this EXACT schema:
{
  "summary": "string - brief overall summary",
  "total_estimated_monthly_savings": number,
  "issues": [
    {
      "title": "string",
      "severity": "High|Medium|Low",
      "resource_type": "string",
      "resource_id": "string",
      "resource_name": "string",
      "estimated_monthly_savings": number,
      "current_sku": "string",
      "proposed_sku": "string",
      "current_cost": number,
      "proposed_cost": number,
      "explanation": "string",
      "fix_command": "string - CLI command to fix"
    }
  ],
  "recommendations": ["string"]
}"""

    agent3_user = f"""Compile the final report from these verified issues with EXACT pricing data from our engine.

CRITICAL RULES:
1. DO NOT ALTER the math numbers (exact_monthly_savings, current_cost, proposed_cost). Copy them exactly.
2. Ensure current_sku and proposed_sku are copied over exactly.
3. ONLY include resources in your output that have actual savings > 0. DO NOT include optimal resources.

Verified Issues:
{json.dumps([iss for iss in verified_issues if iss.get("exact_monthly_savings", 0) > 0], indent=2)}
Total Exact Savings: {total_savings}"""

    try:
        resp_3 = await gemini_chat(client, GEMINI_MODEL, agent3_system, agent3_user, temperature=0.1)
        cleaned_resp = clean_json_response(resp_3)
        analysis = json_repair.loads(cleaned_resp)
        
        # ── Re-attach optimal resources manually ──
        # Agent 3 only processed issues with savings > 0 to prevent JSON truncation.
        # We append the optimal resources back so the frontend can display them all.
        optimal_resources = [iss for iss in verified_issues if iss.get("exact_monthly_savings", 0) <= 0]
        for opt in optimal_resources:
            analysis.setdefault("issues", []).append({
                "title": f"Optimal Configuration: {opt.get('resource_type', 'Resource')}",
                "severity": "Low",
                "resource_type": opt.get("resource_type", ""),
                "resource_id": opt.get("resource_id", ""),
                "resource_name": opt.get("resource_name", ""),
                "estimated_monthly_savings": 0.0,
                "current_sku": opt.get("current_sku", ""),
                "proposed_sku": opt.get("current_sku", ""),
                "current_cost": opt.get("current_cost", 0.0),
                "proposed_cost": opt.get("current_cost", 0.0),
                "explanation": "This resource is running on the most cost-effective configuration for its workload. No changes are recommended.",
                "fix_command": ""
            })

        # ── Merge enrichment data from scanner into final issues ──
        # The AI may drop fields like actual_monthly_cost, optimizer_finding, etc.
        # Re-attach them from the original scan data.
        enrichment_map = {}
        for res in scan_result.get("resources", []):
            full_id = res.get("resource_id", "")
            if full_id:
                short_id = full_id.split('/')[-1]
                payload = {
                    "actual_monthly_cost": res.get("actual_monthly_cost"),
                    "cost_source": res.get("cost_source"),
                    "optimizer_finding": res.get("optimizer_finding"),
                    "optimizer_recommended_sku": res.get("optimizer_recommended_sku"),
                    "optimizer_estimated_savings": res.get("optimizer_estimated_savings"),
                    "optimizer_confidence": res.get("optimizer_confidence"),
                    "full_resource_id": full_id
                }
                enrichment_map[full_id] = payload
                enrichment_map[short_id] = payload
        
        for issue in analysis.get("issues", []):
            rid = issue.get("resource_id", "")
            if rid and rid in enrichment_map:
                payload = enrichment_map[rid]
                issue.update(payload)
                # Restore the full ID so the frontend renders it properly
                issue["resource_id"] = payload.get("full_resource_id", rid)
        
        # Add metadata
        analysis["model_used"] = f"{GEMINI_MODEL} (Multi-Agent Swarm via Gemini)"
        analysis["region"] = scan_result["region"]
        analysis["account_id"] = scan_result["account_id"]
        analysis["resources_analyzed"] = scan_result["total_resources"]
        analysis["architecture"] = "Deterministic Agentic Workflow"
        analysis["scanned_resources"] = scan_result.get("resources", [])
        
        return analysis

    except Exception as e:
        raise AIAnalyzerError(f"Multi-Agent Swarm failed at Reviewer stage: {e}")
