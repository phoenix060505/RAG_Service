# chroma_client.py

import chromadb
from chromadb.config import Settings
from chromadb.utils import embedding_functions
import requests
import json
from typing import List, Dict, Any, Optional
import time

class ChromaDBClient:
    def __init__(self, collection_name="knowledge_chunks", log_callback=print, db_path=None, config: Optional[Dict] = None):
        """
        【V6 - 本地Embedding版】初始化客户端，支持从config加载本地Embedding模型。
        """
        self.log_callback = log_callback
        self.collection_name = collection_name
        self.config = config or {}
        
        if db_path:
            chroma_db_path = db_path
        else:
            chroma_db_path = "./chroma_db"
        
        try:
            import os
            os.environ['ANONYMIZED_TELEMETRY'] = 'False'
            
            self.client = chromadb.PersistentClient(
                path=chroma_db_path,
                settings=Settings(
                    anonymized_telemetry=False,
                    allow_reset=True,
                )
            )

            # 【【【核心修改：从这里开始】】】
            
            # 1. 决定使用哪个嵌入函数
            embedding_cfg = self.config.get('embedding_config')
            if embedding_cfg and embedding_cfg.get('api_url'):
                self.log_callback(f"🚀 检测到本地Embedding配置，将使用模型: {embedding_cfg.get('model_name')}", "INFO")
                self.embedding_function = embedding_functions.OpenAIEmbeddingFunction(
                    api_base=embedding_cfg.get('api_url'),
                    api_key=embedding_cfg.get('api_key', 'not-needed'),
                    model_name=embedding_cfg.get('model_name')
                )
            else:
                self.log_callback("⚠️ 未检测到本地Embedding配置，将使用ChromaDB默认模型 (all-MiniLM-L6-v2)", "WARNING")
                # 如果没有配置，则退回默认值
                self.embedding_function = embedding_functions.DefaultEmbeddingFunction()

            # 2. 确保集合存在，并应用嵌入函数
            self._ensure_collection()
            
            # 【【【核心修改：到这里结束】】】

            self.log_callback(f"✅ ChromaDB客户端初始化成功，路径: {chroma_db_path}, 集合: {self.collection_name}", "SUCCESS")
            
        except Exception as e:
            self.log_callback(f"❌ ChromaDB初始化失败: {e}，请检查服务或文件系统权限。", "ERROR")
            raise

    def _ensure_collection(self):
        """确保集合存在，并在创建时应用指定的嵌入函数"""
        try:
            # get_collection 不需要 embedding_function
            self.collection = self.client.get_collection(name=self.collection_name)
            count = self.collection.count()
            self.log_callback(f"✅ 连接到现有集合: {self.collection_name} (包含 {count} 个文档)", "INFO")
        except Exception:
            try:
                # 【【【核心修改】】】 创建集合时，必须传入我们实例化的 embedding_function
                self.collection = self.client.create_collection(
                    name=self.collection_name,
                    embedding_function=self.embedding_function
                )
                self.log_callback(f"✅ 创建新集合: {self.collection_name}，使用嵌入模型: {self.embedding_function.model_name}", "INFO")
            except Exception as create_error:
                if "already exists" in str(create_error).lower():
                    try:
                        self.collection = self.client.get_collection(name=self.collection_name)
                        count = self.collection.count()
                        self.log_callback(f"✅ 连接到现有集合: {self.collection_name} (包含 {count} 个文档)", "INFO")
                    except Exception as final_error:
                        self.log_callback(f"❌ 无法连接到集合: {final_error}", "ERROR")
                        raise
                else:
                    self.log_callback(f"❌ 无法创建集合: {create_error}", "ERROR")
                    raise

    def add_or_update_chunk(self, chunk_id: str, content: str, metadata: Dict) -> bool:
        """添加或更新知识块，增强数据验证和错误处理"""
        if not chunk_id or not content:
            self.log_callback(f"⚠️ 跳过无效数据: chunk_id={chunk_id}, content_length={len(content) if content else 0}", "WARNING")
            return False
            
        self._ensure_collection()
        
        try:
            safe_metadata = {}
            for k, v in metadata.items():
                if v is None:
                    safe_metadata[k] = ""
                elif isinstance(v, (int, float, bool)):
                    safe_metadata[k] = str(v)
                else:
                    safe_metadata[k] = str(v).strip()
            
            if len(content.strip()) < 5:
                self.log_callback(f"⚠️ 内容过短，跳过: {chunk_id}", "WARNING")
                return False
            
            self.collection.upsert(
                ids=[chunk_id], 
                documents=[content], 
                metadatas=[safe_metadata]
            )
            
            self.log_callback(f"  - ✅ 成功存储知识块: {chunk_id[:20]}... (长度: {len(content)})", "DEBUG")
            return True
            
        except Exception as e:
            self.log_callback(f"❌ 添加知识块失败 {chunk_id}: {e}，请检查数据或服务连接。", "ERROR")
            return False

    def batch_add_or_update_chunks(self, chunks: List[Dict]) -> bool:
        """
        【V4 - 增加最终检查版】批量添加或更新知识块。
        - 核心修复: 在所有批量写入完成后，进行一次强制的文档数量检查，以确保数据真的被写入了。
        """
        if not chunks:
            self.log_callback("⚠️ 没有 chunks 需要处理。", "WARNING")
            return True
            
        self._ensure_collection()
        
        initial_count = self.collection.count()
        total_to_process = len(chunks)
        self.log_callback(f"📊 批量处理开始。初始文档数量: {initial_count}, 待处理数量: {total_to_process}", "INFO")

        try:
            valid_chunks = []
            for chunk in chunks:
                if not chunk.get('id') or not chunk.get('content'):
                    self.log_callback(f"⚠️ 跳过无效chunk: {chunk.get('id', 'unknown')}", "WARNING")
                    continue
                    
                if len(chunk['content'].strip()) < 5:
                    self.log_callback(f"⚠️ 跳过内容过短的chunk: {chunk['id']}", "WARNING")
                    continue
                    
                valid_chunks.append(chunk)
            
            if not valid_chunks:
                self.log_callback("⚠️ 没有有效的chunks需要处理", "WARNING")
                return True
            
            ids = [chunk['id'] for chunk in valid_chunks]
            contents = [chunk['content'] for chunk in valid_chunks]
            metadatas = []
            
            for chunk in valid_chunks:
                safe_metadata = {}
                for k, v in chunk['metadata'].items():
                    if v is None:
                        safe_metadata[k] = ""
                    elif isinstance(v, (int, float, bool)):
                        safe_metadata[k] = str(v)
                    else:
                        safe_metadata[k] = str(v).strip()
                metadatas.append(safe_metadata)
            
            batch_size = 50
            total_processed = 0
            
            for i in range(0, len(valid_chunks), batch_size):
                end_idx = min(i + batch_size, len(valid_chunks))
                batch_ids = ids[i:end_idx]
                batch_contents = contents[i:end_idx]
                batch_metadatas = metadatas[i:end_idx]
                
                try:
                    self.collection.upsert(
                        ids=batch_ids,
                        documents=batch_contents,
                        metadatas=batch_metadatas
                    )
                    
                    self.log_callback(f"  - 批量处理进度: {end_idx}/{total_to_process}", "DEBUG")
                    total_processed += len(batch_ids)
                    time.sleep(0.1)
                    
                except Exception as e:
                    self.log_callback(f"❌ 批量处理第{i//batch_size + 1}批失败: {e}", "ERROR")
                    return False
            
            # 【核心检查】在所有写入完成后，强制检查文档数量
            final_count = self.collection.count()
            expected_count = initial_count + len(valid_chunks)
            if final_count != expected_count:
                self.log_callback(
                    f"❌ 严重错误: 批量写入后文档总数不符！预期 {expected_count} 个，实际只有 {final_count} 个。",
                    "ERROR"
                )
                self.log_callback(
                    "  - 这可能意味着数据写入操作在静默中失败，请检查 ChromaDB 服务或文件系统权限。",
                    "ERROR"
                )
                return False
            
            self.log_callback(f"✅ 批量操作完成，成功处理 {total_processed} 个知识块。最终文档数量: {final_count}", "SUCCESS")
            return True
            
        except Exception as e:
            self.log_callback(f"❌ 批量操作失败: {e}，请检查数据或服务连接。", "ERROR")
            return False

    def query(self, query_texts: List[str], n_results: int = 5, where: Optional[Dict] = None) -> Dict:
        """【已优化】查询方法，改进错误处理和结果验证"""
        if not query_texts or not query_texts[0].strip():
            self.log_callback("⚠️ 查询文本为空", "WARNING")
            # 【修复】当查询文本为空时，直接返回一个空的有效结果，而不是打印警告并返回一个无效的结构
            return {"documents": [[]], "metadatas": [[]], "ids": [[]], "distances": [[]]}
        
        self._ensure_collection()
        
        try:
            query_params = {
                "query_texts": query_texts,
                "n_results": min(n_results, 300),
                "include": ["documents", "metadatas", "distances"]
            }
            
            if where:
                query_params["where"] = where
                self.log_callback(f"  - 执行带过滤条件的查询: {where}", "DEBUG")
            
            results = self.collection.query(**query_params)
            
            if not results or not results.get('ids') or not results['ids'][0]:
                self.log_callback("  - 查询未返回任何结果", "DEBUG")
                return {"documents": [[]], "metadatas": [[]], "ids": [[]], "distances": [[]]}
            
            result_count = len(results['ids'][0])
            self.log_callback(f"  - 查询返回 {result_count} 个结果", "DEBUG")
            
            return results
            
        except Exception as e:
            self.log_callback(f"❌ 查询失败: {e}", "ERROR")
            return {"documents": [[]], "metadatas": [[]], "ids": [[]], "distances": [[]]}
    def _format_results(self, results: Dict) -> List[Dict]:
        """
        【修复版】将ChromaDB的原始查询结果格式化为统一的字典列表。
        - 修复了当结果为空或结构不完整时的健壮性问题。
        """
        if not results or 'ids' not in results or not results['ids'] or not results['ids'][0]:
            return []
            
        formatted_results = []
        ids = results['ids'][0]
        documents = results['documents'][0]
        metadatas = results['metadatas'][0]
        distances = results.get('distances', [[]])[0]
        
        for i, chunk_id in enumerate(ids):
            formatted_results.append({
                "id": chunk_id,
                "content": documents[i] if i < len(documents) else "",
                "metadata": metadatas[i] if i < len(metadatas) else {},
                "distance": distances[i] if i < len(distances) else 0.0
            })

        return formatted_results

    def get_all_chunks(self) -> List[Dict]:
        """【已优化】获取所有知识块，改进分页处理"""
        self._ensure_collection()
        
        try:
            total_items = self.collection.count()
            if total_items == 0:
                return []
            
            self.log_callback(f"📊 数据库中共有 {total_items} 个知识块", "DEBUG")
            
            all_chunks = []
            page_size = 1000
            
            for offset in range(0, total_items, page_size):
                try:
                    limit = min(page_size, total_items - offset)
                    results = self.collection.get(
                        limit=limit,
                        offset=offset,
                        include=["documents", "metadatas"]
                    )
                    
                    if results and results.get('ids'):
                        for i, chunk_id in enumerate(results['ids']):
                            chunk = {
                                'id': chunk_id,
                                'content': results['documents'][i] if i < len(results['documents']) else '',
                                'metadata': results['metadatas'][i] if i < len(results['metadatas']) else {}
                            }
                            all_chunks.append(chunk)
                    
                    self.log_callback(f"  - 已获取 {len(all_chunks)}/{total_items} 个知识块", "DEBUG")
                    
                except Exception as e:
                    self.log_callback(f"❌ 获取第 {offset//page_size + 1} 页数据失败: {e}", "ERROR")
                    break
            
            return all_chunks
            
        except Exception as e:
            self.log_callback(f"❌ 获取所有知识块失败: {e}", "ERROR")
            return []

    def delete_chunks(self, chunk_ids: List[str]) -> bool:
        """【已优化】删除知识块，增加验证和错误处理"""
        if not chunk_ids:
            return True
            
        self._ensure_collection()
        
        try:
            batch_size = 100
            total_deleted = 0
            
            for i in range(0, len(chunk_ids), batch_size):
                batch_ids = chunk_ids[i:i + batch_size]
                try:
                    self.collection.delete(ids=batch_ids)
                    total_deleted += len(batch_ids)
                    self.log_callback(f"  - 删除进度: {total_deleted}/{len(chunk_ids)}", "DEBUG")
                except Exception as e:
                    self.log_callback(f"❌ 删除第{i//batch_size + 1}批失败: {e}", "ERROR")
                    return False
            
            self.log_callback(f"✅ 成功删除 {total_deleted} 个知识块", "INFO")
            return True
            
        except Exception as e:
            self.log_callback(f"❌ 删除操作失败: {e}", "ERROR")
            return False

    def clear_collection(self) -> bool:
        """清空集合中的所有数据"""
        try:
            self._ensure_collection()
            
            all_ids = self.get_all_chunk_ids()
            if not all_ids:
                self.log_callback("集合已经为空", "INFO")
                return True
            
            self.log_callback(f"正在删除 {len(all_ids)} 个知识块...", "INFO")
            success = self.delete_chunks(all_ids)
            
            if success:
                self.log_callback("✅ 集合已清空", "SUCCESS")
            return success
            
        except Exception as e:
            self.log_callback(f"❌ 清空集合失败: {e}", "ERROR")
            return False

    def get_all_chunk_ids(self) -> List[str]:
        """【已优化】获取所有chunk ID，改进分页处理"""
        self._ensure_collection()
        
        try:
            total_items = self.collection.count()
            if total_items == 0:
                return []
            
            all_ids = []
            page_size = 1000
            
            for offset in range(0, total_items, page_size):
                limit = min(page_size, total_items - offset)
                results = self.collection.get(limit=limit, offset=offset)
                if results and results.get('ids'):
                    all_ids.extend(results['ids'])
            
            return all_ids
            
        except Exception as e:
            self.log_callback(f"❌ 获取chunk ID失败: {e}", "ERROR")
            return []

    def keyword_search(self, query_text: str, n_results: int = 5) -> List[Dict]:
        """【已优化】关键词搜索，改进搜索算法和评分机制"""
        if not query_text.strip():
            return []
            
        self.log_callback(f"  - 执行关键词搜索: '{query_text}'", "DEBUG")
        
        try:
            all_chunks = self.get_all_chunks()
            if not all_chunks:
                return []
            
            scored_chunks = []
            query_lower = query_text.lower()
            query_words = query_lower.split()
            
            for chunk in all_chunks:
                content_lower = chunk.get('content', '').lower()
                title_lower = chunk.get('metadata', {}).get('title', '').lower()
                
                score = 0
                
                for word in query_words:
                    score += title_lower.count(word) * 3
                    score += content_lower.count(word) * 1
                
                if query_lower in title_lower:
                    score += 10
                elif query_lower in content_lower:
                    score += 5
                
                if score > 0:
                    scored_chunks.append({'score': score, 'chunk': chunk})
            
            scored_chunks.sort(key=lambda x: x['score'], reverse=True)
            top_chunks = [item['chunk'] for item in scored_chunks[:n_results]]
            
            self.log_callback(f"  - 关键词搜索找到 {len(top_chunks)} 个匹配项", "DEBUG")
            return top_chunks
            
        except Exception as e:
            self.log_callback(f"❌ 关键词搜索失败: {e}", "ERROR")
            return []

    def find_similar_chunks(self, text: str, n_results: int = 5, where_filter: Optional[Dict] = None) -> List[Dict]:
        """【已优化】查找相似块，统一查询接口"""
        query_result = self.query(
            query_texts=[text], 
            n_results=n_results, 
            where=where_filter
        )
        
        similar_chunks = []
        if query_result and query_result.get('ids') and query_result['ids'][0]:
            for i, chunk_id in enumerate(query_result['ids'][0]):
                similar_chunks.append({
                    'id': chunk_id,
                    'content': query_result['documents'][0][i],
                    'metadata': query_result['metadatas'][0][i],
                    'distance': query_result['distances'][0][i] if query_result.get('distances') else 0.0
                })
        
        return similar_chunks
