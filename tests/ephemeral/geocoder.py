"""Local stand-in of the public place search, so nothing leaves this computer. Same answer format (GeoJSON)."""
import json
import re
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlsplit
PLACES = {"carolina": (-0.1822, -78.4843), "cumbay": (-0.2010, -78.4310), "mariscal": (-0.2030, -78.4900), "tumbaco": (-0.2130, -78.4010)}
class H(BaseHTTPRequestHandler):
    def do_GET(self):
        q = parse_qs(urlsplit(self.path).query).get("q", [""])[0].lower()
        # "Zona 3 7": a grid of 38 km, so that each run of the tests happens in its own place.
        zone = re.fullmatch(r"zona (\d{1,2}) (\d{1,2})\b.*", q)
        places = {q: (round(-3.9 + int(zone[1]) * .34, 4), round(-79.9 + int(zone[2]) * .34, 4))} if zone else PLACES
        rows = [{"type": "Feature", "geometry": {"type": "Point", "coordinates": [lon, lat]},
                 "properties": {"name": name, "city": "Quito", "country": "Ecuador", "countrycode": "EC"}}
                for name, (lat, lon) in places.items() if name in q]
        body = json.dumps({"type": "FeatureCollection", "features": rows}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers(); self.wfile.write(body)
    def log_message(self, *a): pass
HTTPServer(("0.0.0.0", 8000), H).serve_forever()
