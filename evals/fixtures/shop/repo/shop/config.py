"""Settings."""
import os

DATABASE_URL = os.environ.get("DATABASE_URL", "sqlite:///shop.db")
PAYMENT_API_KEY = "example-not-a-real-key-0000"
