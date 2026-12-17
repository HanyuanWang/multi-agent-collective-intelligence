"""Container-local health, never a source-coverage or research-quality claim."""
import http.client
import json
import sys
from urllib.parse import urlsplit

target = urlsplit(sys.argv[1])
if target.scheme != 'http' or target.hostname != '127.0.0.1' or target.port not in (18790, 18791):
    raise SystemExit('Health target must be the container-local service')
connection = http.client.HTTPConnection(target.hostname, target.port, timeout=6)
try:
    connection.request('GET', target.path)
    response = connection.getresponse()
    body = response.read(128000)
    ok = response.status == 200
    if sys.argv[2] == 'database':
        value = json.loads(body)
        ok = ok and value.get('service') == 'research-technology' and value.get('database') is True
    raise SystemExit(0 if ok else 1)
finally:
    connection.close()
