
import os
from dotenv import load_dotenv
from google import genai

# Load your existing environment file
load_dotenv("chatbot.env")

API_KEY = os.getenv("GEMINI_API_KEY")
MODEL = os.getenv("GEMINI_MODEL")

if not API_KEY or not MODEL:
    raise ValueError(
        "Gemini API key or model is missing from chatbot.env"
    )

client = genai.Client(api_key=API_KEY)

try:
    response = client.models.generate_content(
        model=MODEL,
        contents="Hello! Introduce yourself briefly."
    )
    print("Gemini connection successful!")
    print(response.text)

except Exception as e:
    print("Gemini connection failed:", e)
