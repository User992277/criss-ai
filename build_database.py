import os
import sys
import json
import yaml
from langchain_chroma import Chroma
from langchain_ollama import OllamaEmbeddings
from langchain_text_splitters import MarkdownHeaderTextSplitter, RecursiveCharacterTextSplitter
from langchain_core.documents import Document

# Initialize local embedding model
embeddings = OllamaEmbeddings(model="nomic-embed-text", base_url="http://127.0.0.1:11434")

# Splitters for different file types
markdown_splitter = MarkdownHeaderTextSplitter(headers_to_split_on=[("#", "Header 1"), ("##", "Header 2"), ("###", "Header 3")])
code_text_splitter = RecursiveCharacterTextSplitter(chunk_size=1000, chunk_overlap=150)

# Target folder
folder_path = "./data_raw/sast-rules"
all_chunks = []

print(f"📂 Reading .md, .json, and .yaml files recursively from: {folder_path}...")

if not os.path.exists(folder_path):
    print(f"❌ Error: The directory '{folder_path}' does not exist.")
    sys.exit(1)

for root, dirs, files in os.walk(folder_path):
    for filename in files:
        file_path = os.path.join(root, filename)
        
        try:
            # 1. HANDLE MARKDOWN (.md)
            if filename.endswith(".md"):
                print(f"   [Markdown] -> {filename}")
                with open(file_path, "r", encoding="utf-8") as f:
                    file_content = f.read()
                    chunks = markdown_splitter.split_text(file_content)
                    for chunk in chunks:
                        chunk.metadata["source"] = filename
                    all_chunks.extend(chunks)

            # 2. HANDLE JSON (.json)
            elif filename.endswith(".json"):
                print(f"   [JSON]     -> {filename}")
                with open(file_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    # Convert formatted JSON to clean string
                    json_str = json.dumps(data, indent=2)
                    chunks = code_text_splitter.create_documents([json_str], metadatas=[{"source": filename}])
                    all_chunks.extend(chunks)

            # 3. HANDLE YAML (.yaml / .yml)
            elif filename.endswith((".yaml", ".yml")):
                print(f"   [YAML]     -> {filename}")
                with open(file_path, "r", encoding="utf-8") as f:
                    data = yaml.safe_load(f)
                    if data:
                        yaml_str = yaml.dump(data, default_flow_style=False)
                        chunks = code_text_splitter.create_documents([yaml_str], metadatas=[{"source": filename}])
                        all_chunks.extend(chunks)

        except Exception as e:
            print(f"   ❌ Execution failure parsing {filename}: {e}")

total_chunks = len(all_chunks)

if total_chunks == 0:
    print("⚠️ No valid files (.md, .json, .yaml) discovered. Processing stopped.")
    sys.exit(0)

print(f"\n🧠 Total Dataset Chunks Created: {total_chunks}")
print("⚙️ Appending chunks to local Chroma DB database... \n")

vectorstore = Chroma(persist_directory="./cyber_db", embedding_function=embeddings)

BATCH_SIZE = 100
total_batches = (total_chunks // BATCH_SIZE) + (1 if total_chunks % BATCH_SIZE != 0 else 0)

for i in range(0, total_chunks, BATCH_SIZE):
    batch = all_chunks[i : i + BATCH_SIZE]
    vectorstore.add_documents(documents=batch)
    
    current_batch = (i // BATCH_SIZE) + 1
    percent = (current_batch / total_batches) * 100
    
    bar_length = 40
    filled_length = int(bar_length * current_batch // total_batches)
    bar = '█' * filled_length + '-' * (bar_length - filled_length)
    
    sys.stdout.write(f"\r|{bar}| {percent:.1f}% Complete (Batch {current_batch}/{total_batches})")
    sys.stdout.flush()

print("\n\n✅ Multi-format dataset successfully ingested into your vector database!")