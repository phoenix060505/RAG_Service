import re
import json
from typing import List, Dict, Any, Optional, Tuple
from thefuzz import fuzz
from datetime import datetime
import tiktoken
import traceback
class PlanningService:
    def __init__(self, integrator):
        self.integrator = integrator
        self._log = self.integrator._log
        self.config = self.integrator.config
        self.llm_service = self.integrator.llm_service
        self.prompts = self.integrator.prompts
        self.TOP_LEVEL_SECTIONS = self.integrator.TOP_LEVEL_SECTIONS
        self.md_service = self.integrator.md_service
        
        try:
            self.tokenizer = tiktoken.get_encoding("cl100k_base")
            self._log("✅ PlanningService加载Tiktoken分词器成功。", "SUCCESS")
        except Exception as e:
            self.tokenizer = None
            self._log(f"⚠️ PlanningService加载Tiktoken分-词器失败: {e}，将回退到字符数估算。", "WARNING")
    def _pre_classify_document_type(self, content: str, source: str) -> str:
            """
            Atomic Unit Or Composite Chapter
            """
            self._log("  - 🔍 预分类文档类型...", "INFO")

            system_prompt = self.prompts.get('document_type_classification_system_prompt',"你是一位文档分类专家。")

            document_summary = self._create_document_summary(content)

            prompt = f"""
    请将自己代入【信息架构师】的角色，根据以下【核心判断准则】和【示例】，分析【待分析文档摘要】，判断其最合适的【文档类型】。

    **【核心判断准则】**

    1.  **完整性优先**: 这份文档本身是不是一个不可分割的、逻辑连贯的整体？
        * **如果是，则为 "Atomic Unit"**。例如：一份完整的规章制度、一篇新闻稿、一份官方发布的培养方案。拆分它会导致上下文丢失，信息不再完整。
        * **如果否，则为 "Composite Chapter"**。例如：一个包含了“餐饮”、“快递”、“校车”等多个独立服务介绍的文档，这些服务彼此之间没有强依赖关系，适合拆分。

    2.  **内容目的**: 这份文档的目的是什么？
        * **单一目的（规定、陈述、指导），则为 "Atomic Unit"**。关键词线索: `培养方案`, `管理规定`, `学生手册`, `年度报告`, `白皮书`, `官方通知`, `章程`。
        * **复合目的（信息罗列、汇编），则为 "Composite Chapter"**。例如将食堂情况、快递服务、校车时刻等信息汇总在一起。

    **【文档类型定义与示例】**

    * **`Atomic Unit` (原子单元)**:
        * **定义**: 文档是一个独立的、完整的、不可分割的单元。即使内部有子标题（如 "一、"、"1.1"），其所有内容也紧密围绕一个核心主题，拆分会导致信息残缺。
        * **正面示例 ✅**:
            * `2024级人工智能专业培养方案.pdf`: 这是一个典型的原子单元，从培养目标到课程设置，所有章节共同构成一个有机的整体。
            * `图书馆入馆须知.txt`: 一份完整的行为准则，必须整体阅读。
            * `关于国庆节放假的官方通知.md`: 一篇完整的新闻或通知。
        * **判断依据**: 强上下文依赖、单一核心主题、官方正式文件。

    * **`Composite Chapter` (复合章节)**:
        * **定义**: 文档是一个信息的“集合”或“容器”，包含多个不同但相关的子主题，这些子主题可以被独立理解，拆分成更小的知识块是合理的。
        * **正面示例 ✅**:
            * `校园生活服务汇总.md`: 可能包含“食堂介绍”、“快递点列表”、“校车时刻表”等多个独立板块。
        * **判断依据**: 弱上下文依赖、多主题并列。

    **【待分析文档摘要】**:
    ---
    源文件名: {source}
    {document_summary}
    ---

    **【你的任务】**
    返回一个JSON对象，其中 `document_type` 的值必须是 "Atomic Unit" 或 "Composite Chapter" 之一。

    **【输出格式】**:
    `{{ "document_type": "Atomic Unit" }}`
    """
            
            response_str = self.llm_service.call_llm(
                prompt, 
                system_prompt, 
                provider=self.integrator.llm_provider,  
                use_json_output=True, 
                max_retries=2
            )
            data = self.llm_service.robust_json_parser(response_str)

            doc_type = data.get("document_type") if data else None

            if doc_type in ["Atomic Unit", "Composite Chapter"]:
                self._log(f"  - ✅ 文档类型被判断为: {doc_type}", "SUCCESS")
                return doc_type
            
            self._log("  - ⚠️ 无法判断文档类型，将采用默认的复合章节处理方式。", "WARNING")
            return "Composite Chapter"

    def _classify_and_tag_by_main_topic(self, content: str) -> Optional[str]:
            """
            阶段一函数：高级分类与打标签。
            - 核心修改: 在分类失败时，返回 None 而不是一个默认分类，以便上层调用者可以中止该块的处理。
            """
            self._log("  - 步骤1.1: 调用LLM进行高级分类...", "INFO")
            
            max_classify_length = 2000
            classify_content = content[:max_classify_length]
            
            system_prompt = self.prompts.get('classification_system_prompt', "你是一个文档分类专家。")
            
            classification_guide = {
                "1. 建筑与设施": "内容关于：图书馆、教学楼、宿舍、食堂、运动场馆等物理建筑的位置、功能、使用指南。",
                "2. 黄页（电话、邮箱、联系方式）": "内容关于：各院系教授的邮箱列表、行政部门电话、后勤服务电话、常用QQ群、邮寄地址等。",
                "3. 校历": "内容关于：学年日历、学期安排、节假日、考试周、注册报到等时间相关信息。",
                "4. 服务与技巧": "内容关于：校园网、VPN、联创打印、校园卡、学生证、软件授权、医保、退税、办事流程等。",
                "5. 生活": "内容关于：住宿规定、餐饮介绍、超市理发店、交通出行、社康就医、军训、书院生活等。",
                "6. 学习": "内容关于：GPA计算、选课指导、培养方案、课程介绍、考试、学习资源、讲座信息等学术相关内容。",
                "7. 餐饮服务": "内容关于：校内各个食堂、餐厅、咖啡店的具体介绍、营业时间、特色菜品等。",
                "8. 社团活动": "内容关于：学生社团的介绍、招新信息、活动安排、团学组织等。",
                "9. 媒体": "内容关于：官方媒体、自媒体、常用校内网站和服务链接等。",
                "10. 交通": "内容关于：校园巴士时刻表、校外公交地铁、火车飞机等来校离校交通方式。",
                "11. 周边": "内容关于：学校周边的商业、娱乐、医疗等设施介绍。",
                "12. 新闻与通知存档": "内容关于：有时效性的新闻、通知、公告的归档信息。"
            }

            prompt = f"""
        请严格根据【分类指南】，分析【待分类文档内容】，并从分类列表中选择一个最合适的顶级章节作为其归属标签。

        **【分类指南 (包含示例)】**:
        ---
        {json.dumps(classification_guide, ensure_ascii=False, indent=2)}
        ---

        **【待分类文档内容】**:
        ---
        {classify_content}
        ---

        **【任务】**: 
        返回一个JSON对象，其中 `main_topic` 的值必须是【分类指南】中的一个主键。
        """
            response_str = self.llm_service.call_llm(
                prompt, 
                system_prompt, 
                provider=self.integrator.llm_provider
            )
            
            data = self.llm_service.robust_json_parser(response_str)

            if data and data.get("main_topic") in self.TOP_LEVEL_SECTIONS:
                topic = data["main_topic"]
                self._log(f"  - ✅ 内容被分类到: 《{topic}》", "SUCCESS")
                return topic
            
            self._log(f"  - ❌ 分类失败或返回不规范，无法确定内容块的归属，将中止对该块的处理。", "ERROR")
            return None
        
    def _decide_update_or_create_for_block(self, block: Dict, main_topic_tag: str, source: str, current_lines: List[str], context: Optional[Dict] = None, block_index: int = 0, total_blocks: int = 1) -> Optional[Dict]:
        """
        【V70 - 时效性信息提取失败降级版】核心决策函数。
        - 核心修改1: 移除了在向量召回失败时直接创建新章节的捷径。
        - 核心修改2: 时效性信息提取失败时，重新执行决策流程但排除归档选项。
        """
        block_content = block.get('content', '')
        block_title = block.get('title', '无标题块')

        # 检查是否是新闻/通知类内容
        is_news_item = "新闻" in source or "通知" in source or "新闻" in block_title or "通知" in block_title
        plan = {}
        
        # 用于控制是否允许归档选项
        allow_archive = True
        retry_without_archive = False
        
        if is_news_item:
            self._log(f"  - 🛡️ [规则强制] 检测到新闻/通知类内容，直接启动归档流程。", "INFO")
            plan["action"] = "summarize_and_archive"
        else:
            retry_without_archive = True  # 标记：如果后续需要重试，则跳过归档选项
        
        # 主决策流程（可能会执行两次）
        while True:
            if not plan or plan.get("action") != "summarize_and_archive":
                self._log(f"  - 🤖 [{'重新' if not allow_archive else '常规'}流程] 启动标准LLM决策{' (已排除归档选项)' if not allow_archive else ''}...", "INFO")
                
                doc_structure = self.integrator.md_service.get_document_structure(current_lines)
                text_for_extraction = f"{source} {block_title}\n{block_content[:200]}"
                weighted_keywords = self.integrator._extract_weighted_keywords(text_for_extraction)
                flat_keywords = [kw for sublist in weighted_keywords.values() for kw in sublist if kw]

                # 1. 向量召回（不再传递 keywords 参数）
                vector_search_k = self.integrator.retrieval_config.get('vector_search_top_k', 100)
                vector_chunks = self.integrator.retrieval_service.find_similar_chunks(
                    queries=f"{block_title}\n{block_content}",
                    top_k=vector_search_k,
                    where_filter={"main_topic_tag": main_topic_tag} if main_topic_tag else {}
                )
                
                # 2. 关键词召回
                keyword_chunks, global_idf_scores = [], {}
                if self.integrator.retrieval_config.get('use_keyword_search', True) and flat_keywords:
                    self._log("  -  L 正在为决策过程执行全局关键词召回...", "INFO")
                    keyword_chunks, global_idf_scores = self.integrator.retrieval_service.keyword_search_with_idf(keywords=flat_keywords)

                # 3. 合并与去重
                all_candidate_chunks = {chunk['id']: chunk for chunk in vector_chunks + keyword_chunks}
                candidate_chunks = list(all_candidate_chunks.values())
                
                if not candidate_chunks:
                     self._log("  - ⚠️ 向量和关键词召回均未找到任何候选块。", "WARNING")
                     # 如果没有候选，可以考虑直接创建一个新章节，或返回None让上层处理
                     return self._fallback_creation(block_content, block_title, source, current_lines)

                self._log(f"  - 召回完成: 共 {len(candidate_chunks)} 个候选块进入排序阶段。", "INFO")

                # 4. Re-ranker 精排
                reranked_chunks = self.integrator.retrieval_service.rerank_chunks(
                    query=f"{source} {block_title}",
                    chunks=candidate_chunks,
                    weighted_keywords=weighted_keywords,
                    global_idf_scores=global_idf_scores
                )


                # 相似度预判断
                if reranked_chunks:
                    top_candidate = reranked_chunks[0]
                    top_score = top_candidate.get('rerank_score', 0.0)
                    candidate_section_number = top_candidate.get('metadata', {}).get('section_number')
                    if candidate_section_number and top_score > 1.5:
                        start_idx, end_idx = self.integrator.md_service.get_block_indices(doc_structure, candidate_section_number)
                        if start_idx != -1:
                            candidate_content = "".join(current_lines[start_idx:end_idx])
                            clean_block_content = self.integrator.md_service.strip_markdown_headers(block_content)
                            clean_candidate_content = self.integrator.md_service.strip_markdown_headers(candidate_content)
                            similarity_score = fuzz.ratio(clean_block_content, clean_candidate_content)
                            if similarity_score > 95:
                                self._log(f"  - ⚡️ [预判断成功] 检测到内容与章节 {candidate_section_number} 高度相似 (相似度: {similarity_score}%)，跳过LLM决策，判定为无需操作。", "SUCCESS")
                                return None

                # 构建决策上下文
                self._log("  - 🧠 正在构建具备Token预算的决策上下文...", "INFO")

                PROMPT_CONTEXT_TOKEN_BUDGET = self.integrator.retrieval_config.get('prompt_context_token_budget', 25000)
                reranker_k = self.integrator.retrieval_config.get('reranker_top_k', 5)
                top_n_candidates = reranked_chunks[:reranker_k]

                candidate_sections_content = []
                current_token_count = 0

                for i, chunk in enumerate(top_n_candidates):
                    target_section_number = chunk.get('metadata', {}).get('section_number')
                    if not target_section_number: continue

                    # 【【【修改点A：获取完整的章节对象】】】
                    target_section_obj = next((s for s in doc_structure if s.get('number') == target_section_number), None)
                    if not target_section_obj: continue
                    
                    start_idx, end_idx = self.integrator.md_service.get_block_indices(doc_structure, target_section_number)
                    if start_idx == -1: continue

                    original_content = "".join(current_lines[start_idx:end_idx])
                    
                    section_token_count = 0
                    if self.tokenizer:
                        section_token_count = len(self.tokenizer.encode(original_content))
                    else:
                        section_token_count = len(original_content)
                    
                    if current_token_count + section_token_count > PROMPT_CONTEXT_TOKEN_BUDGET:
                        self._log(f"    - ⚠️ [Token预算] 上下文Token已达上限({current_token_count}/{PROMPT_CONTEXT_TOKEN_BUDGET})，已截断。", "WARNING")
                        break

                    # 【【【修改点B：为候选章节添加是否为叶子节点的标记】】】
                    is_leaf_node = not self.md_service.has_direct_children(target_section_obj, doc_structure)
                    leaf_status_str = "[叶子节点]" if is_leaf_node else "[父章节]"
                    
                    score = chunk.get('rerank_score', 0.0)
                    # 【【【修改点C：在输出中加入标记】】】
                    candidate_sections_content.append(f"--- 【候选章节 {i+1} (编号: {target_section_number}, 分数: {score:.4f}) {leaf_status_str}】 ---\n{original_content}")
                    current_token_count += section_token_count
                
                all_candidates_str = "\n\n".join(candidate_sections_content)
                
                main_topic_number = main_topic_tag.split('.')[0]
                related_sections = [s for s in doc_structure if s.get('number', '').startswith(main_topic_number + '.')]
                
                existing_sections_info = []
                for section in related_sections[:20]:
                    section_num = section.get('number', '')
                    section_title = section.get('title', '')
                    if section_num and section_title:
                        existing_sections_info.append(f"- {section_num} {section_title}")
                
                existing_sections_str = "\n".join(existing_sections_info) if existing_sections_info else "该分类下暂无现有章节"
                
                system_prompt = self.prompts.get('planning_system_prompt', "你是一位信息架构师。")
                correct_top_level_title = re.sub(r'^\d+\.?\s*', '', main_topic_tag).strip()
                truncated_for_prompt = block_content[:1500] + '...' if len(block_content) > 1500 else block_content

                # 根据是否允许归档来调整可选操作
                available_actions = '"update", "create_nested"' if not allow_archive else '"update", "create_nested", "summarize_and_archive"'
                archive_rule = "" if allow_archive else """
                **【重要提示】**: 本次决策已排除 "summarize_and_archive" 选项。即使内容看起来像时效性信息，也必须选择 "update" 或 "create_nested" 来处理。
                """

                prompt = f"""
    请将自己代入【信息架构师】的角色，为【新知识块】在现有文档中规划最合适的层级位置。

    【任务背景】:
    我正在处理一个来自源文件 '{source}' 的文档，该文档被分成了 {total_blocks} 个逻辑块，当前正在处理第 {block_index + 1} 块。
    当前内容块已被分类到顶级章节: **"{correct_top_level_title}"**

    **【新知识块】**:
    ---
    标题: {json.dumps(block_title)}
    内容: {json.dumps(truncated_for_prompt)}
    ---

    **【决策上下文：目标分类下的现有章节】**:
    ---
    {existing_sections_str}
    ---

    **【决策上下文：经过精排且在Token预算内的最相关候选章节】**:
    {all_candidates_str if all_candidates_str else '"未找到任何相关的原始章节内容，请根据新知识块和章节结构进行判断。"'}
    ---

    **【决策原则与输出格式】**:
    根据以下【架构师核心准则】决策，并严格以JSON格式返回计划。你只能从 {available_actions} 中选择一个操作。
    {archive_rule}

    ---
    **【架构师核心准则】**:
    1.  **【黄金法则1：优先复用现有结构】**:
        * 在规划 `path` 之前，**必须**首先检查【现有章节结构】。
        * 如果大纲中**已存在**一个语义上非常匹配的父章节，你**必须**使用这个已有的章节作为父级，而不是创建一个新的、重复的父级。

    2.  **【【【黄金法则2：`update`只能用于叶子节点】】】**:
        * **`update` 操作的适用范围被严格限制**：你**只能**对那些在【候选章节】中被明确标记为 **[叶子节点]** 的章节使用 `update`。
        * **绝对禁止**对标记为 **[父章节]** 的章节使用 `update`，因为这会破坏其下的所有子章节结构。
        * 如果最相关的是一个[父章节]，你应该选择 `create_nested` 在其下创建一个新的子章节。
        * **这是最高优先级规则，必须严格遵守！**

    3.  **识别时效性内容**: (此规则由程序逻辑处理，你无需选择`summarize_and_archive`)

    4.  **精确更新**: 仅当【新知识块】是对某个【候选章节】**现有主题**的直接修正或补充，**且该章节是[叶子节点]时**，才使用 `update`。

    5.  **识别同级实体**: 如果内容不是时效性的，并且代表一个与【候选章节】中已有内容**并列**的独立实体（例如，一个新的系别），**必须选择 `create_nested`**。

    6.  **智能归纳**: 如果你发现需要一个新的父级来归纳【新知识块】和现有章节，你应该主动创建它。

    7.  **路径精确**: `create_nested` 的 `path` 数组中**绝对不要包含章节编号**，只使用纯文本标题。
    
    8.  **路径完整**: `path` 数组的**第一个元素必须是顶级章节标题**：`"{correct_top_level_title}"`。
    ---

    **【决策输出格式】**:

    1.  **update_multiple**: 如果【新知识块】是对一个或多个【候选章节】现有主题的直接修正或补充，使用此操作。`targets` 必须是一个包含所有相关章节编号的**数组**。如果找不到合适的更新目标，可以返回一个空数组 `[]`。
        `{{ "action": "update_multiple", "reasoning": "...", "targets": ["1.2.3", "5.4.1"] }}`
    2.  **create_nested**: 如果内容是全新的，并且逻辑上应该作为某个现有章节的子章节，使用此操作。
        `{{ "action": "create_nested", "reasoning": "...", "path": ["{correct_top_level_title}", "父章节标题", "新章节标题"] }}`
    {"3.  **summarize_and_archive**:" if allow_archive else ""}
    {'''    `{{ "action": "summarize_and_archive", "reasoning": "...", "result": "..." }}`''' if allow_archive else ""}

    请基于所有上下文，生成你的最终决策JSON。
    """
                response_str = self.llm_service.call_llm(prompt, system_prompt, provider=self.integrator.llm_provider)
                plan = self.llm_service.robust_json_parser(response_str)
            
            if not plan or "action" not in plan:
                self._log("    - ❌ LLM决策解析失败或缺少'action'字段。", "ERROR")
                return None
            
            action = plan.get("action")
            if plan.get("action") == "update":
                self._log("    - ⚠️ [兼容模式] 检测到旧版 'update' 动作，正在尝试转换为新版 'update_multiple'...", "WARNING")
                target_section_number = plan.get("target_section_number")
                
                if target_section_number and isinstance(target_section_number, str):
                    # 转换成功
                    plan["action"] = "update_multiple"
                    plan["targets"] = [target_section_number]
                    del plan["target_section_number"] # 删除旧键
                    self._log("    - ✅ 成功将 'update' 计划转换为 'update_multiple'。", "SUCCESS")
                else:
                    # 这就是你遇到的错误：一个不完整的 'update' 计划
                    self._log(f"    - ❌ 计划验证失败: 旧版 'update' 动作缺少有效的 'target_section_number' 字段。", "ERROR")
                    return None # 验证失败，中止
            # 处理归档操作
            if action == "summarize_and_archive":
                self._log("  - 🔍 判断为时效性信息，启动【信息要素提取】深度处理...", "INFO")
                system_prompt_for_event_extraction = "你是一个信息提取专家，专门从文本中精确提取事件的关键要素，并以严格的JSON格式输出。"
                
                prompt_for_event_extraction = f"""
    请严格根据【待分析文本】的内容，提取事件的关键要素，并以JSON格式返回。

    **【待分析文本】**:
    ---
    标题: {block_title}
    内容: {block_content}
    ---

    **【提取任务与规则】**:
    1.  **严格忠于原文**: 你的所有提取结果都必须直接来源于【待分析文本】，严禁进行任何形式的推断或虚构。
    2.  **找不到则为 null**: 如果文本中没有明确提供某个要素的信息，请将该要素的值设为 `null`。
    3.  **日期提取优先规则**: 在提取 "start_date" 时，必须优先使用文本中的 "开始日期"、"活动日期" 或 "发生日期" 等明确表示事件时间的字段。必须完全忽略 "归档时间"、"发布时间" 或 "处理时间" 等元数据字段。
    4.  **提取以下要素**:
        - **event_name**: 简洁明了的事件标题
        - **start_date**: 事件的开始日期，格式为 YYYY-MM-DD
        - **end_date**: 事件的结束日期，格式为 YYYY-MM-DD (如果是单日事件可与开始日期相同)
        - **status**: "已发布"、"进行中"、"已结束" 之一
        - **type**: 如 "通知"、"活动"、"系统更新"、"政策发布"等
        - **organizer**: 相关的组织者或负责部门
        - **priority**: "高"、"中"、"低" 之一
        - **summary**: 事件的简要描述（50字以内）

    **【输出格式】**:
    ```json
    {{
    "event_name": "...",
    "start_date": "YYYY-MM-DD",
    "end_date": "YYYY-MM-DD",
    "status": "...",
    "type": "...",
    "organizer": "...",
    "priority": "...",
    "summary": "..."
    }}
    ```
    请严格按照规则提取并返回JSON数据。
    """
                event_json_str = self.llm_service.call_llm(prompt_for_event_extraction, system_prompt_for_event_extraction, provider=self.integrator.llm_provider)
                event_data = self.llm_service.robust_json_parser(event_json_str)
                
                # 检查提取结果
                if not event_data or not event_data.get("start_date") or not event_data.get("event_name"):
                    self._log("  - ⚠️ 要素提取失败，无法找到关键的'start_date'或'event_name'。", "WARNING")
                    
                    # 如果是新闻/通知类但提取失败，且还未重试过
                    if retry_without_archive and allow_archive:
                        self._log("  - 🔄 [降级处理] 时效性信息提取失败，重新执行决策流程并排除归档选项...", "INFO")
                        allow_archive = False  # 禁用归档选项
                        plan = {}  # 清空计划，准备重新决策
                        continue  # 重新执行while循环
                    else:
                        self._log("  - ❌ 提取失败且无法降级处理，中止此块处理。", "ERROR")
                        return None
                
                # 提取成功，构建归档内容
                try:
                    event_name = event_data['event_name']
                    start_date_str = event_data['start_date']
                    
                    start_date = datetime.strptime(start_date_str, "%Y-%m-%d")
                    year_str = f"{start_date.year}年"
                    
                    formatted_content = f"""
    事件状态: {event_data.get('status', '待处理')}
    事件类型: {event_data.get('type', '通知')}
    开始日期: {event_data['start_date']}
    结束日期: {event_data.get('end_date', event_data['start_date'])}
    组织者: {event_data.get('organizer', '未知')}
    重要性: {event_data.get('priority', '中')}
    摘要: {event_data.get('summary', '无摘要')}

    详细内容:

    {block_content}

    归档时间: {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
    """

                    plan = {
                        "action": "create_nested",
                        "reasoning": f"归档时效性事件: {event_name}",
                        "path": ["新闻与通知存档", year_str, event_name],
                        "result": formatted_content,
                        "is_archive": True
                    }
                    action = "create_nested"
                    
                except (KeyError, ValueError, TypeError) as e:
                    self._log(f"  - ⚠️ 解析提取的事件要素失败: {e}", "WARNING")
                    
                    # 解析失败，降级处理
                    if retry_without_archive and allow_archive:
                        self._log("  - 🔄 [降级处理] 事件要素解析失败，重新执行决策流程并排除归档选项...", "INFO")
                        allow_archive = False
                        plan = {}
                        continue
                    else:
                        self._log(f"  - ❌ 解析失败且无法降级处理，中止此块处理。", "ERROR")
                        return None
            
            # 到这里说明已经有了有效的plan，跳出循环
            break

# (修改后)

        # 【【【核心修改：用新的、统一的计划处理逻辑替换所有旧的、分散的逻辑】】】
        
        # 步骤1：如果LLM决策是 'update'，执行智能合并
        if plan.get("action") == "update":
            target_section_number = plan.get("target_section_number")
            if not target_section_number:
                self._log(f"    - ❌ 计划验证失败: 'update' 缺少 'target_section_number'。", "ERROR")
                return None

            self._log("  - 📝 [智能合并] 检测到UPDATE计划，启动LLM内容合并...", "INFO")
            structure = self.integrator.md_service.get_document_structure(current_lines)
            target_section = next((s for s in structure if s.get('number') == target_section_number), None)
            
            if target_section:
                # 双重保险：再次检查是否为叶子节点
                is_leaf = not self.md_service.has_direct_children(target_section, structure)
                if not is_leaf:
                    self._log(f"  - ❌ 计划执行中止：LLM违反了黄金法则，试图更新一个父章节({target_section_number})。此操作已被拦截。", "ERROR")
                    return None

                start_idx, end_idx = self.integrator.md_service.get_block_indices(structure, target_section_number)
                original_content = "".join(current_lines[start_idx:end_idx])

                # 调用新的智能合并函数
                merged_content = self._intelligently_merge_content(original_content, block_content, block_title)

                if merged_content and "LLM调用失败" not in merged_content:
                    plan['result'] = merged_content # 将合并后的内容放入plan
                    self._log(f"    - ✅ LLM智能合并成功，为章节 {target_section_number} 生成了新内容。", "SUCCESS")
                else:
                    self._log(f"    - ❌ LLM智能合并失败，中止对块 '{block_title}' 的处理。", "ERROR")
                    return None
            else:
                self._log(f"    - ⚠️ 目标章节 {target_section_number} 未找到，无法执行更新。", "WARNING")
                return None

        # 步骤2：如果LLM决策是 'create_nested'，进行路径验证
        elif plan.get("action") == "create_nested":
            is_archive_flag = plan.get("is_archive", False)
            is_valid_path, corrected_path = self._validate_and_correct_path(
                plan.get("path", []), main_topic_tag, current_lines, is_archive_flag
            )
            if not corrected_path:
                self._log(f"    - ❌ 路径验证和修正失败，无法为该块生成有效的创建计划。", "ERROR")
                return None
            plan['path'] = corrected_path

        # 最终返回经过验证和处理的有效计划
        self._log(f"    - ✅ 计划验证通过: {plan.get('action').upper()}", "SUCCESS")
        self._log(f"    - 💡 决策理由: {plan.get('reasoning', '未提供')}", "INFO")
        return plan
    def _get_context_aware_prompt(self, chunk_content: str, context_info: Dict) -> str:
        """
        【新增】根据上下文信息生成智能prompt
        """
        if not context_info:
            return self._get_generic_structure_prompt(chunk_content)
        
        parent_info = context_info.get('parent_section', '')
        chunk_position = context_info.get('chunk_position', '')
        
        prompt = f"""
这是一个**分块处理**的内容片段，需要结构化处理。

**上下文信息**:
- 父章节: {parent_info}
- 当前位置: {chunk_position}

**当前内容块**:
---
{chunk_content}
---

**处理要求**:
1. **继承父章节的主题域**，不要创建与父章节冲突的标题
2. 如果是首块，可以创建子章节标题；如果是后续块，应该延续前面的结构
3. 使用 ### (三级标题) 或更低层级，不要使用 ## (二级标题)
4. 保持表格格式和内容完整性
5. 直接输出格式化后的内容，不要添加说明

请基于以上要求，将内容转换为合适的 Markdown 格式：
"""
        return prompt


    def _get_section_outline(self, main_topic_tag: str, structure: List[Dict]) -> str:
        main_topic_number = main_topic_tag.split('.')[0]
        outline_lines = []
        
        main_section = next((s for s in structure if s.get('number') == main_topic_number), None)
        if not main_section:
            return "目标章节结构未知。"
            
        main_level = main_section.get('level', 2)
        outline_lines.append(f"- {main_section.get('number')} {main_section.get('title')}")

        children_count = {}
        for section in structure:
            sec_num = section.get('number', '')
            if '.' in sec_num:
                parent_num = '.'.join(sec_num.split('.')[:-1])
                children_count[parent_num] = children_count.get(parent_num, 0) + 1

        for section in structure:
            sec_num = section.get('number', '')
            if sec_num.startswith(main_topic_number + '.') and section.get('level', 0) > main_level:
                parent_num = '.'.join(sec_num.split('.')[:-1])
                
                max_children_to_show = 5 
                if children_count.get(parent_num, 0) > max_children_to_show:
                    siblings = [s for s in structure if '.'.join(s.get('number', '').split('.')[:-1]) == parent_num]
                    try:
                        current_index = siblings.index(section)
                        if current_index >= 2 and current_index < len(siblings) - 2:
                            if current_index == 2: 
                                indent = "  " * (section.get('level', 0) - main_level)
                                outline_lines.append(f"{indent}  ... (已省略 {len(siblings) - 4} 个条目) ...")
                            continue 
                    except ValueError:
                        pass 

                indent = "  " * (section.get('level', 0) - main_level)
                outline_lines.append(f"{indent}- {section.get('number')} {section.get('title')}")
                
        if len(outline_lines) <= 1:
            return "目标章节下暂无子目录。"
            
        return "\n".join(outline_lines)
    def _validate_and_correct_path(self, path: List[str], main_topic_tag: str, current_lines: List[str], is_archive: bool = False) -> Tuple[bool, List[str]]:
            if not path or not isinstance(path, list):
                self._log(f"  - ❌ 路径验证失败：LLM返回了无效或空的路径。", "ERROR")
                return False, []

            is_valid = True
            
            if is_archive:
                return True, path
            if '（续）' in path[-1] or '(续)' in path[-1]:
                return True, path

            doc_structure = self.integrator.md_service.get_document_structure(current_lines)
            correct_top_level_title = re.sub(r'^\d+\.?\s*', '', main_topic_tag).strip()
            
            first_element_cleaned = re.sub(r'^\d+(\.\d+)*\s*', '', str(path[0])).strip()
            if self.integrator.md_service.normalize_title(first_element_cleaned) != self.integrator.md_service.normalize_title(correct_top_level_title):
                path.insert(0, correct_top_level_title)
                is_valid = False
                self._log(f"  - ⚠️ [路径顶级目录纠正] LLM规划的路径 '{' -> '.join(map(str, path[1:]))}' 缺少或顶级目录错误，已自动补全。", "WARNING")

            
            reconstructed_path = []
            current_level_nodes = [s for s in doc_structure if s['level'] == 1]
            
            SIMILARITY_THRESHOLD = 90 

            for i, path_part in enumerate(path):
                if not current_level_nodes:
                    reconstructed_path.extend(path[i:])
                    self._log(f"  - ℹ️ [路径查找] 路径 '{' -> '.join(path[:i])}' 已是末端，后续部分 '{' -> '.join(path[i:])}' 将被创建。", "DEBUG")
                    break

                best_match_node = None
                highest_score = 0
                
                normalized_path_part = self.integrator.md_service.normalize_title(path_part)

                for node in current_level_nodes:
                    score = fuzz.ratio(normalized_path_part, self.integrator.md_service.normalize_title(node['title']))
                    if score > highest_score:
                        highest_score = score
                        best_match_node = node
                
                if best_match_node and highest_score >= SIMILARITY_THRESHOLD:
                    reconstructed_path.append(best_match_node['title'])
                    
                    parent_number = best_match_node['number']
                    parent_level = best_match_node['level']
                    current_level_nodes = [
                        s for s in doc_structure 
                        if s.get('parent_number') == parent_number and s.get('level') == parent_level + 1
                    ]
                    self._log(f"  - ✅ [路径匹配] '{path_part}' 成功匹配到现有章节 '{best_match_node['number']} {best_match_node['title']}' (相似度: {highest_score}%)", "DEBUG")
                else:
                    reconstructed_path.extend(path[i:])
                    self._log(f"  - ℹ️ [路径查找] 在当前层级未找到 '{path_part}' 的匹配项，后续部分将作为新路径创建。", "DEBUG")
                    break

            original_path_str = " -> ".join(map(str, path))
            reconstructed_path_str = " -> ".join(map(str, reconstructed_path))

            if original_path_str != reconstructed_path_str:
                self._log(f"  - 🔄 [路径智能修正] 原始规划路径: '{original_path_str}'", "SUCCESS")
                self._log(f"  - ➡️ 已修正为实际路径: '{reconstructed_path_str}'", "SUCCESS")
                is_valid = False 

            return is_valid, reconstructed_path
    def _create_document_summary(self, content: str, max_len: int = 4000) -> str:
        """
        为大型文档创建一个紧凑但有代表性的摘要，用于LLM预分类。
        """
        char_count = len(content)
        line_count = len(content.split('\n'))
        
        headings = re.findall(r'^(#{2,3})\s+(.*)', content, re.MULTILINE)
        headings_str = "\n".join([f"{h[0]} {h[1]}" for h in headings[:20]]) 
        
        head_snippet = content[:500]
        middle_snippet = content[char_count//2 : char_count//2 + 300] if char_count > 1000 else ""
        tail_snippet = content[-500:]
        
        summary = f"""
[文档元数据]
总字数: {char_count}
总行数: {line_count}
标题数量: {len(headings)}

[文档标题列表 (最多20个)]
{headings_str if headings else "无"}
...

[文档开头摘要 (前500字符)]
{head_snippet}
...

[文档中部摘要 (300字符)]
{middle_snippet}
...

[文档结尾摘要 (后500字符)]
{tail_snippet}
"""
        return summary[:max_len]


    def execute_plan_on_document(self, plan: Dict, current_lines: List[str], block_content: str, source: str) -> Tuple[List[str], Optional[str], Optional[str]]:
        """在主线程中，安全地执行一个抽象计划。"""
        action = plan.get("action")
        # 如果是创建操作，从path获取标题；否则用一个通用标题
        block_title = plan.get("path", [""])[-1] if action == 'create_nested' else block_content[:20]

        content_to_check = plan.get("result", block_content)
        if not self.md_service.is_content_meaningful(content_to_check):
            self._log(f"  - ⚠️ [写入前检查] 计划为章节 '{block_title}' 写入的内容无意义，已中止此计划。", "WARNING")
            return current_lines, None, None 

        self._log(f"  - 正在应用计划: {block_title} -> {action.upper()}", "INFO")

        try:
            if action == 'update_multiple':
                target_numbers = plan.get("targets", [])
                
                # 如果LLM决定更新，但找不到任何目标，则记录日志并中止
                if not target_numbers:
                    self._log(f"  - ℹ️ LLM决策为更新，但未找到具体目标章节。该知识块 '{block_title}' 未作修改。", "INFO")
                    return current_lines, None, None

                working_lines = list(current_lines)
                commit_messages = []
                affected_sections = set()

                for target_number in target_numbers:
                    self._log(f"    - 🔄 正在对章节 {target_number} 执行批量更新...", "DEBUG")
                    
                    current_structure = self.md_service.get_document_structure(working_lines)
                    target_section = next((s for s in current_structure if s.get('number') == target_number), None)
                    
                    if not target_section:
                        self._log(f"    - ⚠️ 跳过: 目标章节 {target_number} 在当前文档状态中未找到。", "WARNING")
                        continue

                    start_idx, end_idx = self.md_service.get_block_indices(current_structure, target_number)
                    original_content = "".join(working_lines[start_idx:end_idx])

                    merged_content = self._intelligently_merge_content(original_content, block_content, block_title)

                    if merged_content and "LLM调用失败" not in merged_content:
                        updated_lines_after_merge, success = self.md_service.apply_update_plan(working_lines, target_number, merged_content, source)
                        if success:
                            working_lines = updated_lines_after_merge
                            commit_messages.append(f"更新了章节 {target_number}")
                            affected_sections.add(target_number)
                        else:
                            self._log(f"    - ❌ 应用更新到章节 {target_number} 失败。", "ERROR")
                    else:
                        self._log(f"    - ❌ 智能合并章节 {target_number} 的内容失败。", "ERROR")

                if commit_messages:
                    final_commit_message = f"批量更新了 {len(affected_sections)} 个章节: {', '.join(sorted(list(affected_sections)))}"
                    return working_lines, final_commit_message, list(affected_sections)
                else:
                    return current_lines, None, None
            
            elif action in ['create_nested', 'create_sibling']:
                content_to_write = plan.get("result") if 'result' in plan else block_content
                title_to_write = plan.get("path", [""])[-1]

                updated_lines, metadata, was_applied = self.md_service.apply_creation_plan(
                    current_lines, plan, title_to_write, content_to_write, source
                )
                if was_applied:
                    affected_section_number = metadata.get('section_number')
                    commit_message = f"创建了新章节: {' -> '.join(plan.get('path', []))}"
                    return updated_lines, commit_message, affected_section_number

        except Exception as e:
            self._log(f"  - ❌ 应用计划时发生错误: {block_title} - {e}", "ERROR")
            traceback.print_exc()

        return current_lines, None, None


    def _intelligently_merge_content(self, original_content: str, new_info_block: str, block_title: str) -> Optional[str]:
        """
        【【【新增功能：智能合并】】】
        使用LLM来智能地将新信息合并到原始内容中，而不是简单地追加。
        """
        self._log(f"    - 🧠 调用LLM对章节内容进行智能合并...", "DEBUG")

        system_prompt = self.prompts.get('intelligent_merge_system_prompt',"你是一位精通Markdown的文本编辑专家。你的任务是根据用户的更新请求，以最小的侵入性、最自然的方式修改原文。")

        prompt = f"""
请仔细阅读【原始内容】和【新信息】。你的任务是将【新信息】的内容智能地合并到【原始内容】中。

**【原始内容】** (这是文档中已有的章节内容):
---
{original_content}
---

**【新信息】** (这是需要应用到原始内容中的更新):
---
标题: {block_title}
内容: {new_info_block}
---

**【核心编辑准则】**:
1.  **精准定位**: 在【原始内容】中找到与【新信息】主题最相关的位置。例如，如果要更新一个人的邮箱，就应该找到那个人的那一行，并只修改邮箱部分。
2.  **最小侵入**: 只修改必要的部分。**绝对不要**删除或重写与【新信息】无关的原始内容。保持原始内容的结构、格式和其他所有信息不变。
3.  **无痕融入**: 更新后的内容应该看起来像是最初就是这样写的，格式和风格要与原文保持一致。
4.  **完整返回**: 你的回答必须是**完整的、合并后**的Markdown章节内容。
5.  **直接输出**: 直接输出合并后的Markdown文本，不要包含任何解释或代码块标记。

现在，请执行合并操作并返回完整的、更新后的章节内容。
"""
        try:
            merged_content = self.llm_service.call_llm(
                prompt,
                system_prompt,
                provider=self.integrator.llm_provider,
                use_json_output=False,
                max_retries=2
            )
            return merged_content
        except Exception as e:
            self._log(f"    - ❌ LLM在执行智能合并时发生错误: {e}", "ERROR")
            traceback.print_exc()
            return None          
