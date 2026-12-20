import os
from dotenv import load_dotenv
from google import genai
from google.genai import types

load_dotenv()

client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))

# Test 1: Gemini Embeddings (Titan ki jagah)
embedding_response = client.models.embed_content(
    model=os.getenv("GEMINI_EMBED_MODEL"),
    contents="Hello Gemini",
    config=types.EmbedContentConfig(output_dimensionality=1536),
)

embedding = embedding_response.embeddings[0].values
print("Embedding dimension:", len(embedding))

# Test 2: Gemini Chat (Nova Lite ki jagah)
chat_response = client.models.generate_content(
    model=os.getenv("GEMINI_CHAT_MODEL"),
    contents="Explain RAG in one sentence.",
    config=types.GenerateContentConfig(max_output_tokens=200),
)

print("Gemini Response:", chat_response.text)