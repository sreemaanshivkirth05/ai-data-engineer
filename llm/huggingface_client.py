import os
from dotenv import load_dotenv
from huggingface_hub import InferenceClient

from .base import LLMClient

load_dotenv()


class HuggingFaceClient(LLMClient):
    def __init__(self, model=None):
        self.model_id = model or os.getenv("HF_MODEL_ID", "Qwen/Qwen2.5-7B-Instruct")
        self.api_key = os.getenv("HF_TOKEN")

        if not self.api_key:
            raise ValueError("HF_TOKEN missing in .env")

        self.client = InferenceClient(api_key=self.api_key, timeout=25)

    def generate(self, prompt: str, max_tokens: int = 1400) -> str:
        response = self.client.chat.completions.create(
            model=self.model_id,
            messages=[{"role": "user", "content": prompt}],
            max_tokens=max_tokens,
        )
        return response.choices[0].message.content