"""How gunicorn serves rekskemma. Everything comes from the settings file."""
import os

bind = f"{os.environ.get('REKSKEMMA_BIND', '127.0.0.1')}:{os.environ.get('REKSKEMMA_PORT', '8000')}"
# Threads, not one connection per worker: a browser that opens a connection and
# sends nothing on it must not hold up everyone else. Each request has its own
# database connection, so threads are safe.
workers = 2
worker_class = "gthread"
threads = 8
# The code belongs to root and the service account cannot write beside it.
control_socket_disable = True
# With a certificate set, the port speaks HTTPS and nothing else.
if os.environ.get("REKSKEMMA_CERTFILE"):
    certfile = os.environ["REKSKEMMA_CERTFILE"]
    keyfile = os.environ["REKSKEMMA_KEYFILE"]
