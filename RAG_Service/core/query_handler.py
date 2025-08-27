import re
import json
import jieba
from typing import List, Dict, Any, Optional, Tuple, Union
import requests
import traceback
import tiktoken
class QueryHandlerMixin:
    def _decompose_complex_query(self, user_query: str) -> List[str]:
        """【V2 - 调用路径修复版】判断并分解复杂问题。"""
        system_prompt = self.prompts.get('complex_query_decomposition_system_prompt', "你是一个逻辑分析专家。")
        prompt = f"""
    请分析以下【用户问题】。如果它只包含一个查询意图，请在 "sub_queries" 数组中仅返回原始问题。如果它明显包含多个独立的查询意图，请将其拆分为多个简单的子问题。

    **【用户问题】**:
    "{user_query}"

    **【判断标准】**:
    - 包含“和”、“以及”、“另外”等连词，且连接的是不同主题。
    - 同时询问不同类型的信息（例如，同时问手续和地点）。

    **【输出格式示例1 (简单问题)】**:
    {{
    "sub_queries": ["图书馆怎么走？"]
    }}

    **【输出格式示例2 (复杂问题)】**:
    {{
    "sub_queries": [
        "大一新生报到需要办理哪些手续？",
        "南科大校内有哪些食堂或餐厅？"
    ]
    }}

    请返回你的判断结果。
    """
        response_str = self.llm_service.call_llm(
            prompt, 
            system_prompt, 
            provider=self.llm_provider,
            use_json_output=True, 
            max_retries=2
        )
        data = self.llm_service.robust_json_parser(response_str)

        if data and 'sub_queries' in data and isinstance(data['sub_queries'], list) and data['sub_queries']:
            return data['sub_queries']
        
        return [user_query]
    
    def _answer_single_query(self, user_query: str) -> Tuple[str, List[str], List[str]]:
        """
        在禁用Reranker时，增加本地混合排序逻辑，综合考量向量距离和关键词匹配。
        """
        full_section_contexts = []
        raw_chunk_contexts = []

        try:
            with open(self.master_doc_path, 'r', encoding='utf-8') as f:
                current_lines = f.readlines()
            text_outline = self.md_service.get_document_outline(current_lines)
        except Exception as e:
            self._log(f"❌ 查询开始时无法读取主文档或生成大纲: {e}", "ERROR")
            return "抱歉，读取知识库时遇到问题，请稍后重试。", [], []

        if self.retrieval_config.get('use_query_expansion', True):
            self._log("  - 步骤1.1: 理解并扩展查询...", "INFO")
            expanded_queries = self._expand_and_clarify_query(user_query, text_outline)
        else:
            self._log("  - 步骤1.1: 理解并扩展查询... (已停用)", "INFO")
            expanded_queries = [user_query]
        
        self._log("  - 步骤1.2: 提取并分类关键词...", "INFO")
        weighted_keywords = self._extract_weighted_keywords(user_query)
        flat_keywords = [kw for sublist in weighted_keywords.values() for kw in sublist if kw]
        
        self._log("  - 步骤2: 执行召回...", "INFO")
        
        vector_search_k = self.retrieval_config.get('vector_search_top_k', 100)
        vector_chunks = self.retrieval_service.find_similar_chunks(queries=expanded_queries, top_k=vector_search_k)
        
        keyword_chunks = []
        global_idf_scores = {}
        if self.retrieval_config.get('use_keyword_search', True):
            self._log("  -  L 正在执行全局关键词召回...", "INFO")
            keyword_chunks, global_idf_scores = self.retrieval_service.keyword_search_with_idf(keywords=flat_keywords)
        else:
             self._log("  -  L 全局关键词召回... (已停用)", "INFO")

        all_candidate_chunks_list = vector_chunks + keyword_chunks
        all_candidate_chunks_map = {}
        for chunk in all_candidate_chunks_list:
            if chunk['id'] not in all_candidate_chunks_map:
                all_candidate_chunks_map[chunk['id']] = chunk
        
        candidate_chunks = list(all_candidate_chunks_map.values())
        
        if not candidate_chunks:
            return "抱歉，找不到相关信息。", [], []
        
        self._log(f"  - 召回完成: 共 {len(candidate_chunks)} 个候选块进入排序阶段。", "INFO")

        if self.use_reranker:
            self._log("  - 步骤3: 调用Re-ranker对候选块进行加权精排...", "INFO")
            reranked_chunks = self.retrieval_service.rerank_chunks(
                query=user_query, 
                chunks=candidate_chunks, 
                weighted_keywords=weighted_keywords,
                global_idf_scores=global_idf_scores
            )
        else:
            self._log("  - 步骤3: 调用Re-ranker... (已停用), 执行本地混合排序。", "INFO")

            KEYWORD_WEIGHTS = {'person': 1.5, 'department': 1.3, 'location': 1.2, 'topic': 1.0}
            BASE_BOOST_INCREMENT = 0.1
            DEFAULT_DISTANCE = 1.5  # 为仅被关键词召回的块设置一个默认惩罚距离

            for chunk in candidate_chunks:
                # 步骤A: 获取基础距离
                distance = chunk.get('distance', DEFAULT_DISTANCE)

                # 步骤B: 计算关键词加成系数
                total_boost_factor = 1.0
                boosting_keywords_details = []
                # 注意: 此处使用 metadata 中的 raw_content 进行匹配，更准确
                content_to_search = chunk.get('metadata', {}).get('raw_content', chunk.get('content', '')).lower()

                for category, keywords in weighted_keywords.items():
                    weight = KEYWORD_WEIGHTS.get(category, 1.0)
                    for kw in keywords:
                        if kw.lower().strip() in content_to_search:
                            idf_score = global_idf_scores.get(kw.lower().strip(), 1.0)
                            boost_amount = BASE_BOOST_INCREMENT * weight * idf_score
                            total_boost_factor += boost_amount
                            boosting_keywords_details.append(f"'{kw}'(IDF:{idf_score:.2f})")
                
                # 步骤C: 计算最终得分 (分数越小越好)
                final_score = distance / total_boost_factor
                chunk['local_rerank_score'] = final_score
                
                # 步骤D: 存储日志信息
                chunk['log_details'] = {
                    'distance': distance,
                    'boost_factor': total_boost_factor,
                    'boosting_keywords': boosting_keywords_details
                }

            # 步骤E: 根据新的本地分数进行排序
            reranked_chunks = sorted(candidate_chunks, key=lambda x: x.get('local_rerank_score', float('inf')))

            # 步骤F: 更新日志，使其能反映混合排序过程
            self._log(f"    - 📊 本地混合排序完成 (Top {final_context_top_k} 详情):", "DEBUG")
            for i, chunk in enumerate(reranked_chunks[:final_context_top_k]):
                details = chunk.get('log_details', {})
                metadata = chunk.get('metadata', {})
                title = metadata.get('title', '未知标题')
                section_number = metadata.get('section_number', 'N/A')

                dist_str = f"{details.get('distance', 999):.4f}"
                boost_str = f"x{details.get('boost_factor', 1.0):.2f}"
                final_score_str = f"{chunk.get('local_rerank_score', 999):.4f}"

                log_msg_title = f"    - [#{i+1}] {section_number} {title[:30]}..."
                log_msg_dist =  f"      - 基础距离: {dist_str}"
                if details.get('boosting_keywords'):
                    log_msg_boost = f"      - 关键词加成: {boost_str} (来自: {', '.join(details.get('boosting_keywords'))})"
                else:
                    log_msg_boost = f"      - 关键词加成: {boost_str} (无关键词匹配)"
                log_msg_final = f"      - 最终得分: {final_score_str} (计算: {dist_str} / {details.get('boost_factor', 1.0):.2f})"
                self._log(log_msg_title, "DEBUG")
                self._log(log_msg_dist, "DEBUG")
                self._log(log_msg_boost, "DEBUG")
                self._log(log_msg_final, "DEBUG")

        final_context_top_k = self.retrieval_config.get('final_context_top_k', 10)
        raw_chunk_contexts = [
            chunk.get('metadata', {}).get('raw_content', '') 
            for chunk in reranked_chunks[:final_context_top_k]
        ]

        self._log("  - 步骤4: 构建用于【生成答案】的智能压缩上下文...", "INFO")
        
        CONTEXT_TOKEN_BUDGET = 10000
        try:
            import tiktoken
            tokenizer = tiktoken.get_encoding("cl100k_base")
        except:
            tokenizer = None

        final_context_parts = []
        seen_section_numbers = set()
        current_token_count = 0
        
        doc_structure = self.md_service.get_document_structure(current_lines)

        for chunk in reranked_chunks:
            metadata = chunk.get('metadata', {})
            section_number = metadata.get('section_number')
            
            if not section_number or section_number in seen_section_numbers:
                continue

            section_index = next((i for i, s in enumerate(doc_structure) if s.get('number') == section_number), -1)
            if section_index == -1:
                continue
            
            start_line, end_line = self.md_service.get_section_own_content_indices(current_lines, doc_structure, section_index)
            if start_line >= end_line:
                continue

            full_section_content = "".join(current_lines[start_line:end_line]).strip()
            
            if tokenizer:
                section_token_count = len(tokenizer.encode(full_section_content))
            else:
                section_token_count = len(full_section_content)

            if current_token_count + section_token_count > CONTEXT_TOKEN_BUDGET:
                break

            full_path = metadata.get('full_path', metadata.get('title', '无标题'))
            final_context_parts.append(f"【来源章节 {section_number}: {full_path}】\n{full_section_content}\n\n---\n\n")
            full_section_contexts.append(full_section_content)
            
            current_token_count += section_token_count
            seen_section_numbers.add(section_number)

        if not final_context_parts:
            return "抱歉，虽然找到了相关内容，但在构建最终答案时出错。", [], []

        context_for_llm = "".join(final_context_parts)

        system_prompt = self.prompts.get('query_system_prompt', 
            "你是一个严谨、忠实的问答助手。你的任务是严格根据【背景知识】，用简洁、清晰的自然语言回答【用户问题】。"
            "你必须直接回答问题，禁止复述或罗列【背景知识】中的原始内容。"
        )
        prompt = f"""
**【背景知识】**:
---
{context_for_llm}
---

**【核心指令】**:
1.  仔细阅读并理解【背景知识】。
2.  根据这些知识，直接、明确地回答下面的【用户问题】。
3.  如果【背景知识】中没有足够的信息来回答，请回复：“抱歉，我在知识库中找不到关于您问题的确切答案。”
4.  你的回答必须是最终的、经过提炼的答案，而不是对背景材料的简单罗列。

**【用户问题】**:
{user_query}

**【你的回答】**:
"""
        
        final_answer = self.llm_service.call_llm(
            prompt, 
            system_prompt,
            provider=self.llm_provider,
            use_json_output=False
        )
        
        final_answer = final_answer if final_answer else "抱歉，生成回答时遇到错误。"
        
        return final_answer, full_section_contexts, raw_chunk_contexts


    def _expand_and_clarify_query(self, user_query: str, text_outline: str) -> List[str]:
        """【V2 - 调用路径修复版】使用LLM对用户查询进行理解和扩展。"""
        self._log("    - 🧠 生成大纲感知的扩展查询...", "DEBUG")
        
        system_prompt = self.prompts.get('query_expansion_system_prompt', "你是一个查询优化专家。")
        prompt = f"""
    请分析以下【用户查询】和【手册大纲】，为用户的查询生成2-3个更具体、更可能命中手册内容的搜索查询。

    **【手册大纲】**:
    ---
    {text_outline}
    ---

    **【用户查询】**:
    "{user_query}"

    **【要求】**:
    1.  生成的查询**必须**优先使用【手册大纲】中出现的章节标题和术语。
    2.  第一个查询应是对原始查询的直接优化或核心意图的提炼。
    3.  返回一个JSON对象，其中 `expanded_queries` 键的值是一个包含所有查询（包括原始查询）的字符串列表。

    **【输出格式示例】**:
    ```json
    {{
    "expanded_queries": [
        "查找王融老师的邮箱",
        "在教师通讯录中搜索王融",
        "黄页（电话、邮箱、联系方式）页中关于王融的联系方式"
    ]
    }}
    ```
    """
        response_str = self.llm_service.call_llm(
            prompt, 
            system_prompt, 
            provider=self.llm_provider,
            use_json_output=True, 
            max_retries=2
        )
        data = self.llm_service.robust_json_parser(response_str)

        if data and 'expanded_queries' in data and isinstance(data['expanded_queries'], list):
            queries = data['expanded_queries']
            if user_query not in queries:
                queries.insert(0, user_query)
            return list(dict.fromkeys(queries))
        
        return [user_query]
    def _extract_weighted_keywords(self, text_to_analyze: str) -> Dict[str, List[str]]:
        """
        提取带权重的关键词，增加本地备份提取
        """
        self._log(f"    -  启动多重关键词提取: '{text_to_analyze[:50]}...'", "DEBUG")
        
        # 本地关键词提取作为备份
        def extract_local_keywords(text: str) -> Dict[str, List[str]]:
            """本地关键词提取备份方案"""
            result = {"person": [], "department": [], "location": [], "topic": []}
            
            # 人名模式：中文姓名
            person_pattern = r'[\u4e00-\u9fa5]{2,4}(?:教授|副教授|讲师|老师|博士|先生|女士|同学)?'
            persons = re.findall(person_pattern, text)
            result["person"] = [p.replace('教授', '').replace('副教授', '').replace('讲师', '').replace('老师', '').replace('博士', '').replace('先生', '').replace('女士', '').replace('同学', '') for p in persons if len(p.replace('教授', '').replace('副教授', '').replace('讲师', '').replace('老师', '').replace('博士', '').replace('先生', '').replace('女士', '').replace('同学', '')) >= 2]
            
            # 院系模式
            dept_pattern = r'[\u4e00-\u9fa5]+(?:系|学院|中心|研究院|实验室|部门)'
            departments = re.findall(dept_pattern, text)
            result["department"] = list(set(departments))
            
            # 地点模式
            location_pattern = r'[\u4e00-\u9fa5]+(?:楼|室|厅|园|区|路|街|门|馆|场|台|站)'
            locations = re.findall(location_pattern, text)
            result["location"] = list(set(locations))
            
            # 用jieba提取主题词
            if jieba:
                words = jieba.cut(text)
                topics = [w for w in words if len(w) >= 2 and w not in ['的', '了', '在', '是', '我', '你', '他', '她', '它', '们', '这', '那', '一', '个', '和', '与', '或', '但', '也', '就', '都', '被', '把', '地', '得', '着', '等']]
                result["topic"] = list(set(topics))[:5]  # 限制数量
            
            return result
        
        # 首先尝试LLM提取
        try:
            system_prompt = self.prompts.get('ner_keyword_extraction_system_prompt', "你是一个高度精确的命名实体识别（NER）和关键词提取专家。"
                "你的任务是严格按照预设的分类，从给定文本中提取所有关键实体，并以严格的JSON格式返回结果。"
            )
            
            top_level_sections_context = json.dumps(self.TOP_LEVEL_SECTIONS, ensure_ascii=False)

            prompt = f"""
        请在【南科手册上下文】的背景下，分析以下【待分析文本】，并抽取出符合【实体分类】的所有关键词。

        **【南科手册上下文】**: 
        这是一个关于大学生活信息的知识库，其顶级分类包含：{top_level_sections_context}。请优先识别与此背景相关的实体。

        **【实体分类】**:
        - `person`: 人名（不要加上职务）
        - `department`: 组织/院系名
        - `location`: 地点/设施名
        - `topic`: 核心主题/服务名

        **【待分析文本】**:
        "{text_to_analyze}"

        **【输出格式示例】**:
        ```json
        {{
        "person": [],
        "department": [],
        "location": [],
        "topic": []
        }}
        """
            
            response_str = self.llm_service.call_llm(
                prompt, 
                system_prompt, 
                provider=self.llm_provider,
                use_json_output=True, 
                max_retries=2
            )
            data = self.llm_service.robust_json_parser(response_str)

            if data and isinstance(data, dict):
                # 验证返回的数据结构
                default_result = {"person": [], "department": [], "location": [], "topic": []}
                for key in default_result:
                    if key in data and isinstance(data[key], list):
                        default_result[key] = data[key]
                
                # 检查是否提取到了足够的关键词
                total_keywords = sum(len(v) for v in default_result.values())
                if total_keywords > 0:
                    self._log(f"    - ✅ LLM提取到分类实体: {json.dumps(default_result, ensure_ascii=False)}", "SUCCESS")
                    return default_result
                
        except Exception as e:
            self._log(f"    - ⚠️ LLM关键词提取失败: {e}", "WARNING")
        
        self._log("    - 🔧 使用本地备份方案提取关键词...", "INFO")
        local_result = extract_local_keywords(text_to_analyze)
        self._log(f"    - ✅ 本地提取到关键词: {json.dumps(local_result, ensure_ascii=False)}", "SUCCESS")
        return local_result
    

    def query_knowledge_base(self, user_query: str) -> str:
        self._log(f"\n--- 接收到新查询: '{user_query}' ---", "INFO")
        
        sub_queries = self._decompose_complex_query(user_query)
        
        if len(sub_queries) > 1:
            self._log(f"  - 🔍 检测到复杂问题，已分解为 {len(sub_queries)} 个子问题: {sub_queries}", "INFO")
            all_answers = []
            for i, sub_q in enumerate(sub_queries):
                self._log(f"\n--- 正在处理子问题 {i+1}/{len(sub_queries)}: '{sub_q}' ---", "INFO")
                answer, _, _ = self._answer_single_query(sub_q)
                if "无法回答" not in answer and "抱歉" not in answer:
                    all_answers.append(f"【关于“{sub_q}”的回答】:\n{answer}")
            
            if not all_answers:
                return "抱歉，对于您问题的各个方面，我在知识库中都找不到相关信息。"
            
            self._log("  - 步骤5: 综合所有子问题的答案...", "INFO")
            system_prompt = self.prompts.get('query_answer_synthesis_system_prompt',"你是一个善于总结和表达的助手。请将下面提供的多个独立答案，整合成一段通顺、连贯、有条理的最终回复。")
            prompt = f"""
请将以下【独立答案集】中的信息，整合成一个完整、流畅的最终回复，以回答用户的原始问题。

**用户的原始问题是**: "{user_query}"

**【独立答案集】**:
---
{''.join(all_answers)}
---

请生成最终的综合性回答。
"""
            final_summary = self.llm_service.call_llm(
                prompt, 
                system_prompt, 
                provider=self.llm_provider, 
                use_json_output=False
            )
            return final_summary
        
        final_answer, _, _ = self._answer_single_query(user_query)
        return final_answer