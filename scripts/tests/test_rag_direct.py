
import asyncio
import os
from pathlib import Path
from dotenv import load_dotenv
from paper2slides.rag import RAGClient, RAGConfig, RAG_PAPER_QUERIES, RAG_QUERY_MODES

# Ensure .env is loaded
load_dotenv(dotenv_path="paper2slides/.env")

async def test_rag():
    # Use a dummy base directory
    base_dir = Path("outputs/test_debug")
    storage_dir = base_dir / "rag_storage"
    output_dir = base_dir / "rag_output"
    storage_dir.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)

    input_path = "sources/uploads/d2a571c1-9ba5-4456-9ed7-da3e332786dc/veo_video_scenario_slides.pdf"
    
    rag_config = RAGConfig.with_paths(
        storage_dir=str(storage_dir),
        output_dir=str(output_dir)
    )

    print(f"API Key: {os.getenv('RAG_LLM_API_KEY')[:8]}...")
    print(f"Base URL: {os.getenv('GOOGLE_GENAI_BASE_URL')}")

    async with RAGClient(config=rag_config) as rag:
        print("Indexing file...")
        batch_result = await rag.index_batch(
            file_paths=[input_path],
            output_dir=str(output_dir),
            recursive=True,
            show_progress=True
        )
        print(f"Indexing completed: {batch_result}")

        print("Running query...")
        # Just try one query to see what happens
        queries = {"paper_info": [RAG_PAPER_QUERIES["paper_info"][0]]}
        results = await rag.batch_query_by_category(
            queries_by_category=queries,
            modes_by_category=RAG_QUERY_MODES,
        )
        print(f"Results: {results}")

if __name__ == "__main__":
    asyncio.run(test_rag())
