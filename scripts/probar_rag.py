"""Muestra que devuelve Pinecone (score, fuente, seccion) para una consulta, sin LLM ni MIN_SCORE.
Uso:  python scripts/probar_rag.py "tu consulta" """
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from dotenv import load_dotenv
from common import ROOT, get_embeddings
from langchain_pinecone import PineconeVectorStore

load_dotenv(ROOT / ".env")
store = PineconeVectorStore(index_name=os.environ["INDEX_NAME"], embedding=get_embeddings())
query = " ".join(sys.argv[1:])
print(f"MIN_SCORE actual: {os.getenv('MIN_SCORE')}\n")
for doc, score in store.similarity_search_with_score(query, k=6):
    print(f"{score:.2f}  {doc.metadata.get('source')}  | {doc.metadata.get('section', '')}")