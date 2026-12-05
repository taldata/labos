import os

# gunicorn loads this file automatically from the working directory, so it also
# applies when the Render dashboard overrides the start command.

workers = 2
threads = 4
worker_class = "gthread"
timeout = 120
graceful_timeout = 30
keepalive = 5
max_requests = 1000
max_requests_jitter = 50
worker_tmp_dir = "/dev/shm"
preload_app = True
accesslog = "-"
errorlog = "-"
control_socket_disable = True

# Render's proxy connects from private addresses it doesn't publish, and the
# service has no other ingress, so trust every peer for X-Forwarded-Proto.
# Without this gunicorn ignores the header and wsgi.url_scheme stays "http".
forwarded_allow_ips = os.environ.get("FORWARDED_ALLOW_IPS", "*")
secure_scheme_headers = {"X-FORWARDED-PROTO": "https"}
# With every peer trusted, don't let clients set SCRIPT_NAME/PATH_INFO via headers.
forwarder_headers = ""
