import requests
import math
from typing import List, Dict, Union, Optional, Tuple

class RetrievalService:
    def __init__(self, integrator: any):
        """初始化检索服务"""
        self.integrator = integrator
        self._log = self.integrator._log
        self.use_reranker = self.integrator.use_reranker
        self.reranker_config = self.integrator.reranker_config
        self.md_service = self.integrator.md_service
        self.chroma_client = self.integrator.chroma_client

    def find_similar_chunks(self, queries: Union[str, List[str]], top_k: int, where_filter: Optional[Dict] = None) -> List[Dict]:
        """
        此函数现在只负责执行纯粹的向量检索，不再处理关键词。
        """
        if isinstance(queries, str):
            query_texts = [queries]
        else:
            query_texts = queries

        self._log(f"  - 纯向量召回阶段: 准备获取 top {top_k} 个候选块...", "DEBUG")

        results = self.chroma_client.query(
            query_texts=query_texts, 
            n_results=top_k, 
            where=where_filter or {}
        )
        
        if not results or not results.get('ids') or not results['ids'][0]:
            return []
        
        # 格式化输出
        candidates = []
        for i, chunk_id in enumerate(results['ids'][0]):
            candidates.append({
                "id": chunk_id,
                "content": results['documents'][0][i],
                "metadata": results['metadatas'][0][i],
                "distance": results['distances'][0][i]
            })
        return candidates

    def keyword_search_with_idf(self, keywords: List[str]) -> Tuple[List[Dict], Dict[str, float]]:
        """
        遍历整个数据库，通过在每个Chunk的原始内容中直接搜索关键词来查找匹配项，
        并计算每个关键词的全局IDF分数。
        新增逻辑：如果一个关键词匹配的文档数超过阈值，则将其视为噪音并忽略。
        """
        if not keywords:
            return [], {}

        self._log("  - 全局关键词搜索阶段: 正在扫描所有Chunk的原始内容...", "INFO")
        all_chunks = self.chroma_client.get_all_chunks()
        total_chunks = len(all_chunks)
        if total_chunks == 0:
            return [], {}

        query_keywords_set = {kw.lower() for kw in keywords if kw}
        doc_freq = {kw: 0 for kw in query_keywords_set}

        for chunk in all_chunks:
            raw_content = chunk.get('metadata', {}).get('raw_content', '')
            if not raw_content:
                raw_content = self.md_service.clean_markdown_content(chunk.get('content', ''))
            content_for_search = raw_content.lower()
            
            for kw in query_keywords_set:
                if kw in content_for_search:
                    doc_freq[kw] += 1
        
        KEYWORD_FREQUENCY_THRESHOLD = 300  
        valid_keywords = set()
        for kw, freq in doc_freq.items():
            self._log(f"    - 关键词 '{kw}' 在原始内容中命中 {freq} 次", "DEBUG")
            if 0 < freq < KEYWORD_FREQUENCY_THRESHOLD:
                valid_keywords.add(kw)
            else:
                if freq >= KEYWORD_FREQUENCY_THRESHOLD:
                    self._log(f"    - ⚠️ 关键词 '{kw}' 命中次数过多({freq} > {KEYWORD_FREQUENCY_THRESHOLD})，已被当作噪音忽略。", "WARNING")

        if not valid_keywords:
            self._log("    - ⚠️ 所有关键词均因过于常见或未命中而被忽略，关键词搜索无结果。", "WARNING")
            return [], {}

        self._log(f"  - 经过滤后，有效的关键词为: {list(valid_keywords)}", "INFO")
        
        matched_chunks_map = {}
        for chunk in all_chunks:
            raw_content = chunk.get('metadata', {}).get('raw_content', '')
            if not raw_content:
                raw_content = self.md_service.clean_markdown_content(chunk.get('content', ''))
            content_for_search = raw_content.lower()
            if any(kw in content_for_search for kw in valid_keywords):
                matched_chunks_map[chunk['id']] = chunk
                idf_scores = {}
        for kw, freq in doc_freq.items():
            idf = math.log((1 + total_chunks) / (1 + freq)) + 1
            idf_scores[kw] = idf
            if kw in valid_keywords:
                 self._log(f"    - 有效关键词 '{kw}' 的全局IDF分数为: {idf:.4f}", "DEBUG")

        final_matched_chunks = list(matched_chunks_map.values())
        self._log(f"  - 全局内容搜索命中 {len(final_matched_chunks)} 个高价值关键词块。", "SUCCESS")
        
        return final_matched_chunks, idf_scores

    def rerank_chunks(self, query: str, chunks: List[Dict], weighted_keywords: Dict[str, List[str]], global_idf_scores: Dict[str, float]) -> List[Dict]:
        """
        使用传入的全局IDF分数进行动态加权，替换了原有的本地sklearn TF-IDF计算。
        """
        if not self.use_reranker or not self.reranker_config or not chunks:
            self._log("  - ⚠️ Re-ranker未启用、未配置或无候选块，跳过精排。", "WARNING")
            return chunks

        KEYWORD_WEIGHTS = {'person': 1.5, 'department': 1.3, 'location': 1.2, 'topic': 1.0}
        BASE_BOOST_INCREMENT = 0.1 

        self._log("  - 🤖 调用Re-ranker并应用【全局动态IDF】精排...", "INFO")

        docs = [chunk['content'] for chunk in chunks]
        all_keywords = [kw for sublist in weighted_keywords.values() for kw in sublist]
        rerank_query = f"{query} {' '.join(all_keywords)}"
        
        api_url = self.reranker_config['api_url']
        headers = self.reranker_config['get_headers']()
        data = {"model": self.reranker_config['model'], "query": rerank_query, "documents": docs}
        
        rerank_results = None
        max_retries = 3

        for attempt in range(max_retries):
            try:
                response = requests.post(api_url, headers=headers, json=data, timeout=360)
                response.raise_for_status()
                rerank_results = response.json()
                self._log(f"    - ✅ Re-ranker API调用成功 (尝试次数: {attempt + 1})。", "SUCCESS")
                break 
            except Exception as e:
                self._log(f"    - ⚠️ Re-ranker API调用失败 (尝试次数: {attempt + 1}/{max_retries}): {e}", "WARNING")
                if attempt < max_retries - 1:
                    import time; self._log(f"    - ⏱️ 将在5秒后重试...", "INFO"); time.sleep(5)
                else:
                    self._log(f"    - ❌ 已达到最大重试次数，Re-ranker精排失败。", "ERROR"); return sorted(chunks, key=lambda x: x.get('distance', float('inf')))
        
        if not rerank_results:
            return sorted(chunks, key=lambda x: x.get('distance', float('inf')))

        try:
            processed_chunks = []
            for result in rerank_results.get('results', []):
                original_index = result['index']
                semantic_score = result['relevance_score']
                chunk_to_process = chunks[original_index]

                chunk_content_lower = self.md_service.clean_markdown_content(chunk_to_process['content']).lower()
                total_boost_factor = 1.0
                boosting_keywords_details = []

                for category, keywords in weighted_keywords.items():
                    weight = KEYWORD_WEIGHTS.get(category, 1.0)
                    for kw in keywords:
                        if kw.lower().strip() in chunk_content_lower:
                            # 【【【核心修改点：使用传入的全局IDF】】】
                            idf_score = global_idf_scores.get(kw.lower().strip(), 1.0) # 如果没找到，默认值为1
                            boost_amount = BASE_BOOST_INCREMENT * weight * idf_score
                            total_boost_factor += boost_amount
                            boosting_keywords_details.append(f"'{kw}'(IDF:{idf_score:.2f})")
                
                final_score = semantic_score * total_boost_factor
                chunk_to_process['rerank_score'] = final_score
                chunk_to_process['log_details'] = {
                    'semantic_score': semantic_score,
                    'boost_factor': total_boost_factor,
                    'boosting_keywords': boosting_keywords_details
                }
                processed_chunks.append(chunk_to_process)
            
            reranked_chunks = sorted(processed_chunks, key=lambda x: x['rerank_score'], reverse=True)
            
            # (详细日志记录逻辑保持不变)
            final_context_top_k = self.integrator.config.get('final_context_top_k', 10)
            self._log(f"    - 📊 动态加权计算过程 (Top {final_context_top_k} 详情):", "DEBUG")
            for i, chunk in enumerate(reranked_chunks[:final_context_top_k]):
                details = chunk.get('log_details', {}); metadata = chunk.get('metadata', {})
                title = metadata.get('title', '未知标题'); section_number = metadata.get('section_number', 'N/A')
                log_msg_title = f"    - [#{i+1}] {section_number} {title[:30]}..."
                log_msg_sem =   f"      - 语义分数: {details.get('semantic_score', 0.0):.4f}"
                if details.get('boosting_keywords'):
                    log_msg_boost = f"      - 关键词加成: x{details.get('boost_factor', 1.0):.2f} (来自: {', '.join(details.get('boosting_keywords'))})"
                else:
                    log_msg_boost = f"      - 关键词加成: x1.00 (无关键词匹配)"
                log_msg_final = f"      - 最终得分: {chunk.get('rerank_score', 0.0):.4f} (计算: {details.get('semantic_score', 0.0):.4f} * {details.get('boost_factor', 1.0):.2f})"
                self._log(log_msg_title, "DEBUG"); self._log(log_msg_sem, "DEBUG"); self._log(log_msg_boost, "DEBUG"); self._log(log_msg_final, "DEBUG")

            return reranked_chunks
        except Exception as e:
            self._log(f"    - ⚠️ 在对Reranker结果进行动态加权时失败: {e}", "WARNING")
            return sorted(chunks, key=lambda x: x.get('distance', float('inf')))