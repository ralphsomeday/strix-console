import re,math
from urllib.parse import urlsplit
from fastapi import HTTPException

def azure_options(endpoint,api_version,input_cost=None,output_cost=None):
    parsed=urlsplit(endpoint.strip())
    if parsed.scheme!="https" or parsed.username or parsed.password or parsed.port not in (None,443) or parsed.path not in ("","/") or parsed.query or parsed.fragment or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}\.openai\.azure\.com",parsed.hostname or ""):
        raise HTTPException(422,"Use your Azure OpenAI resource root: https://RESOURCE.openai.azure.com (no deployment path or query)")
    if not re.fullmatch(r"20[0-9]{2}-[0-9]{2}-[0-9]{2}(?:-preview)?",api_version):
        raise HTTPException(422,"Enter the supported Azure API version as YYYY-MM-DD or YYYY-MM-DD-preview")
    options={"endpoint":"https://"+parsed.hostname,"api_version":api_version}
    if input_cost is not None or output_cost is not None:
        if any(not isinstance(x,(int,float)) or not math.isfinite(x) or not 0<x<=10000 for x in (input_cost,output_cost)):
            raise HTTPException(422,"Provide positive input and output prices per million tokens for your custom deployment")
        options.update(input_cost_per_mtok=input_cost,output_cost_per_mtok=output_cost)
    return options
