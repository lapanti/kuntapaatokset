"""kuntapaatokset — scrape and analyze Finnish municipal decisions from municipal portals.

Generic over any `<municipality>.oncloudos.com` Dynasty/CloudOS site and over KTweb (Triplan)
portals. Point it at a municipality via `config/municipalities/<slug>.yaml`; the engine named
there owns URLs and page layout, and every engine writes the same meeting JSON.
"""

__version__ = "0.1.0"
