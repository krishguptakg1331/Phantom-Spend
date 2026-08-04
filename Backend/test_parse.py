import re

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
        # Need to handle strings to ignore braces inside strings!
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
            
    text = re.sub(r',\s*([\]}])', r'\1', text)
    return text.strip()

print(clean_json_response("""
Here is the json:
{
  "key": "value",
  "nested": {"a": [1,2,3]},
}
Wait, I shouldn't add trailing text... { } [ ]
"""))
