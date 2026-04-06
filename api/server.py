"""Flask REST API server for the human operator interface."""
from __future__ import annotations
from flask import Flask
from .routes import api_bp


def create_app() -> Flask:
    app = Flask(__name__)
    app.register_blueprint(api_bp)

    @app.route("/health")
    def health():
        return {"status": "ok"}

    return app


def run_server(pm_agent=None, host: str = "127.0.0.1", port: int = 8080) -> None:
    """Run the Flask server in a thread. Pass pm_agent for project creation."""
    from .routes import set_pm_agent
    if pm_agent:
        set_pm_agent(pm_agent)
    app = create_app()
    app.run(host=host, port=port, threaded=True, use_reloader=False)
