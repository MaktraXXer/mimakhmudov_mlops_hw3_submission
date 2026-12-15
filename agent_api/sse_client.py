"""Small SSE reader shared by CLI, smoke checks and later evaluation."""
import json


def events(response):
    response.raise_for_status()
    name = None
    data = []
    for line in response.iter_lines():
        if line.startswith('event:'):
            name = line[6:].strip()
        elif line.startswith('data:'):
            data.append(line[5:].lstrip(' '))
        elif not line and name and data:
            yield name, json.loads('\n'.join(data))
            name, data = None, []
