"""
pip install -e /Users/shosaku/agents
Provides the `agents` CLI command.
"""
from setuptools import setup, find_packages

setup(
    name="agents-system",
    version="0.1.0",
    description="Multi-agent autonomous software development system",
    packages=find_packages(exclude=["tests*", "workspace*"]),
    python_requires=">=3.10",
    install_requires=[
        "anthropic>=0.40.0",
        "peewee>=4.0.0",
        "flask>=3.0.0",
        "websockets>=12.0",
        "python-dotenv>=1.0.0",
        "requests>=2.31.0",
        "pyyaml>=6.0",
    ],
    entry_points={
        "console_scripts": [
            "agents=cli:main",
        ],
    },
)
