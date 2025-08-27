import re
import json
import hashlib
from typing import List, Dict, Optional
import nltk 


class MarkdownChunker:
    def __init__(self, integrator):
        self.integrator = integrator
        self._log = self.integrator._log
        self.config = self.integrator.config
        self.llm_service = self.integrator.llm_service
        self.TOP_LEVEL_SECTIONS = self.integrator.TOP_LEVEL_SECTIONS
        self.prompts = self.integrator.prompts
        self.service = None

    def set_service(self, service): 
        """接收并保存对顶层 service 的引用"""
        self.service = service            

    def _semantic_preprocessing_and_chunking(self, content: str) -> str:
        """
        语义预处理与分块层。
        """
        # 如果内容本身已经有多个三级以上的标题，说明可能已经处理过或结构良好，直接跳过
        header_count = len(re.findall(r'^###+\s+', content, re.MULTILINE))
        if header_count > 3:
            self._log("  - 📄 内容结构已足够细化，跳过语义预分块。", "INFO")
            return content

        # 如果内容主体是一个大型表格，也跳过拆分
        lines = content.strip().split('\n')
        table_line_count = sum(1 for line in lines if line.strip().startswith('|'))
        if len(lines) > 0 and (table_line_count / len(lines)) > 0.7:
            self._log("  - 📄 检测到内容主体为大型表格，保持其完整性，跳过语义预分块。", "INFO")
            return content


        self._log("  - 🧠 启动“原子化”语义预分块，将混合内容按独立操作拆分...", "INFO")
        
        system_prompt = self.prompts.get('semantic_chunking_system_prompt', "你是一位文档结构分析师。")
        
        top_level_sections_str = json.dumps(self.TOP_LEVEL_SECTIONS, ensure_ascii=False, indent=2)

        prompt = f"""
    请将自己代入【信息重构专家】的角色，仔细分析【原始内容】，将其重构为多个逻辑独立的Markdown片段。

    **【文档顶级分类列表 (最终归档参考)】**:
    ---
    {top_level_sections_str}
    ---

    **【重构核心原则 (Core Principles)】**:
    1.  **优先保持结构 (Structure First)**: 如果一段内容已经是结构化的（例如一个完整的表格、一个联系人列表），**必须保持其完整性**，不能将其拆散。这是最高优先级原则。
    2.  **拆分独立信息 (Isolate Disparate Info)**: 只拆分那些在语义上完全独立、不相关的“叙述性”信息块。
    3.  **一个逻辑单元 = 一个板块**:
        - 一个完整的“教师通讯录”表格是【一个板块】。
        - 一条关于“校园网服务更新”的通知是【一个板块】。
        - 一个包含多个相关步骤的“报销流程指南”是【一个板块】。

    **【实例教学 (包含错误与正确做法)】**:
    ---
    **示例1：处理【结构化表格】**

    * **【待处理的原始内容】**:
        ### 2.1.2 物流，餐饮，康体，后勤
        | 名称 | 地点 | 电话 |
        | :--- | :--- | :--- |
        | 菜鸟驿站 | 荔园2栋 | 18123456789 |
        | 顺丰快递 | 欣园3栋 | 18223456789 |
        | 圆通快递 | 慧园1栋 | 18323456789 |

    * **【错误❌的拆分方式】**:
        ### 菜鸟驿站信息
        | 名称 | 地点 | 电话 |
        | :--- | :--- | :--- |
        | 菜鸟驿站 | 荔园2栋 | 18123456789 |

        ### 顺丰快递信息
        | 名称 | 地点 | 电话 |
        | :--- | :--- | :--- |
        | 顺丰快递 | 欣园3栋 | 18223456789 |

    * **【正确✅的处理方式 (保持结构完整)】**:
        ### 2.1.2 物流，餐饮，康体，后勤
        | 名称 | 地点 | 电话 |
        | :--- | :--- | :--- |
        | 菜鸟驿站 | 荔园2栋 | 18123456789 |
        | 顺丰快递 | 欣园3栋 | 18223456789 |
        | 圆通快递 | 慧园1栋 | 18323456789 |
    ---
    **示例2：处理【混合叙述性信息】**

    * **【待处理的原始内容】**:
        ## 校园服务更新通知
        大家好，本周有两项重要更新。首先，图书馆的在线座位预定系统将于下周一升级，期间系统将暂停服务半天。另外，为了方便大家，一食堂门口新增了一台24小时的自助咖啡机，欢迎大家使用。

    * **【正确✅的拆分方式】**:
        ### 图书馆座位预定系统升级通知
        图书馆的在线座位预定系统将于下周一升级，期间系统将暂停服务半天。

        ### 一食堂新增自助咖啡机
        为了方便大家，一食堂门口新增了一台24小时的自助咖啡机，欢迎大家使用。
    ---

    **【你的任务】**:
    现在，请严格遵循【重构核心原则】和【实例教学】，将下面的【原始内容】进行最合理的重构。

    **【核心要求】**:
    1.  **智能判断**: 灵活运用原则，不要对已结构化的内容进行不必要的拆分。
    2.  **标题层级**: 统一使用 `###` (三级标题)。如果原始内容已有合适的标题，请尽量保留。
    3.  **标题内容**: 标题必须精准概括该逻辑块的核心内容。
    4.  **内容完整**: 100%保留原始信息，不要修改或概括。
    5.  **直接输出**: 直接输出重构后的完整Markdown文本，不要包含任何解释或代码块标记。

    **【原始内容】**:
    {content}
    """
        restructured_content = self.llm_service.call_llm(prompt, system_prompt, provider=self.integrator.llm_provider, use_json_output=False, max_retries=3)

        if "LLM调用失败" in restructured_content or not restructured_content.strip():
            self._log("  - ⚠️ 语义预分块失败，将使用原始内容继续处理。", "WARNING")
            return content
        
        self._log("  - ✅ 智能语义重构成功。", "SUCCESS")
        return restructured_content            

    def _generate_overview_title_with_llm(self, parent_title: str, parent_content: str) -> Optional[str]:
        """
        使用LLM为“概述”子章节生成标题。
        - 核心修复: 移除了过于严格且存在Bug的、基于关键词重叠的“防幻觉”检查。
                    现在更多地依赖Prompt中的约束来引导LLM，只保留基本的长度验证，
                    从而避免错误地拒绝LLM生成的合理标题。
        """
        self._log(f"    - 🧠 尝试为 '{parent_title}' 的内容生成智能概述标题...", "DEBUG")
        
        default_prompt = (
            "你是一位精通信息架构和内容概括的专家。你的任务是为一段文本生成一个简洁、精准、高度概括的标题。"
            "这个标题将作为原始内容的子章节标题。"
        )
        system_prompt = self.prompts.get('overview_title_generation_system_prompt', default_prompt)

        prompt = f"""
    请仔细阅读以下【原始内容】，它原本属于父章节“{parent_title}”。现在，这部分内容需要被移动到一个新的子章节中。
    请为这个新的子章节生成一个最合适的标题。

    **【核心要求】**:
    1.  **精准概括**: 标题必须高度概括【原始内容】的核心主旨。
    2.  **避免冗余**: 不要使用“概述”、“总结”、“简介”这类通用词汇。
    3.  **简洁明了**: 标题应尽可能简短，易于理解。
    4.  **【重要约束】**: 如果【原始内容】非常简短或只是一个占位符（如 "待补充..."），信息量不足以提炼出一个具体标题，请直接返回 “**通用信息**” 这四个字。
    5.  **直接输出**: 你的回答必须是纯文本的标题，不要包含任何引号、JSON、Markdown标记或解释性文字。

    **【父章节标题】**:
    {parent_title}

    **【原始内容】** (最多1000字符):
    ---
    {parent_content[:1000]}
    ---

    现在，请生成最合适的子章节标题：
    """
        
        try:
            response = self.llm_service.call_llm(prompt, system_prompt, provider=self.integrator.llm_provider, use_json_output=False, max_retries=2)

            if response and "LLM调用失败" not in response:
                clean_title = response.strip().replace('"', '').replace("'", "").replace("标题：", "").strip()
                
                if 2 < len(clean_title) < 50:
                    return clean_title
                else:
                    self._log(f"    - ⚠️ LLM生成的标题 '{clean_title}' 长度不符合要求，已拒绝。", "WARNING")
                    return None
                
        except Exception as e:
            self._log(f"    - ❌ LLM生成标题时发生异常: {e}", "ERROR")
            
        return None    

    def _is_already_well_structured(self, content: str) -> bool:
        """检查内容是否已经具有良好的Markdown结构"""
        # 计算标题的数量
        header_count = len(re.findall(r'^#{1,6}\s+', content, re.MULTILINE))
        # 计算总行数
        line_count = len(content.split('\n'))
        
        # 如果标题数量占总行数的比例较高，认为已经结构化
        if line_count > 0 and header_count / line_count > 0.1:
            return True
        
        # 检查是否有表格、列表等结构化元素
        has_tables = '|' in content and ('---' in content or ':-:' in content)
        has_lists = bool(re.search(r'^\s*[\*\-\+\d\.]\s+', content, re.MULTILINE))
        
        # 如果内容已经包含多种结构化元素，认为结构良好
        if has_tables and has_lists and header_count >= 2:
            return True
            
        return False

    def _determine_structure_strategy(self, content: str, main_topic_tag: str) -> str:
        """
        根据内容特征和归属大类，智能判断结构化策略
        """
        if not main_topic_tag:
            return "通用内容"
            
        content_lower = content.lower()
        
        # 检测内容特征
        has_contact_info = bool(re.search(r'@\w+\.edu\.cn|电话|邮箱|联系', content))
        has_table_structure = '|' in content and ('姓名' in content or '名称' in content)
        has_teacher_names = bool(re.search(r'[\u4e00-\u9fff]{2,4}(?:教授|副教授|讲师|老师)', content))
        has_department_info = bool(re.search(r'(系|学院|工程|科学|Department)', content))
        has_course_info = bool(re.search(r'(课程|学分|GPA|成绩|考试)', content))
        has_life_info = bool(re.search(r'(住宿|餐饮|生活|宿舍|食堂)', content))
        has_service_info = bool(re.search(r'(服务|系统|平台|网站|申请)', content))
        has_activity_info = bool(re.search(r'(社团|活动|组织|俱乐部)', content))
        
        # 根据归属大类和内容特征确定策略
        if main_topic_tag == "2. 黄页（电话、邮箱、联系方式）":
            if has_teacher_names and has_department_info and has_contact_info:
                return "教师通讯录"
            elif has_contact_info and has_table_structure:
                return "联系方式表格"
            else:
                return "通讯录信息"
        
        elif main_topic_tag == "6. 学在南科":
            if has_course_info:
                return "课程学习"
            else:
                return "学术资源"
        
        elif main_topic_tag == "5. 生活在南科":
            if has_life_info:
                return "校园生活"
            else:
                return "生活服务"
        
        elif main_topic_tag == "4. 服务与技巧":
            return "服务指南"
        
        elif main_topic_tag == "8. 社团活动":
            return "活动组织"
        
        else:
            return "通用内容"

    def _get_targeted_structure_prompt(self, content: str, main_topic_tag: str, strategy: str) -> str:
        """
        根据策略生成精准的结构化prompt，增加层级控制和完整性约束
        """
        # 检测内容特征，特别是教师通讯录
        is_teacher_directory = bool(re.search(r'### [^#\n]+系[\s\S]*?\| 姓名 \| 邮箱 \|', content))
        has_multiple_departments = len(re.findall(r'### [^#\n]+系', content)) > 1
        
        # 分析当前内容的层级结构
        max_existing_level = self._analyze_content_header_levels(content)
        recommended_max_level = min(max_existing_level + 1, 4)  # 限制最大到四级标题
        
        base_requirements = f"""
**基本要求**:
1. 保持原有的章节结构和层级关系
2. 标题层级严格限制在 # 到 {'#' * recommended_max_level} 之间
3. 对于表格数据，严格保持原有格式 | 姓名 | 邮箱 |
4. 不要删减任何信息内容
5. 不要创建过深的层级嵌套
6. 直接输出格式化后的内容，不要添加说明文字
7. 确保所有内容都有合适的归属章节
"""
        
        if strategy == "教师通讯录" and is_teacher_directory:
            if has_multiple_departments:
                specific_requirements = f"""
**专门处理** (多系教师通讯录):
- 这是一个包含多个系别的教师通讯录
- 每个系别应该保持为 ### 三级标题 (不能超过 {'#' * recommended_max_level})
- 保持系别名称完整：如 "### 力学与航空航天工程系"、"### 机械与能源工程系"
- 每个系别下的教师表格必须保持完整
- 不要添加额外的层级或合并系别
- 系别顺序保持原有顺序
- 【重要】不要在系别下再创建子标题

**输出格式要求**:
```
### 力学与航空航天工程系
| 姓名 | 邮箱 |
| :--- | :--- |
| [教师姓名](链接) | 邮箱地址 |

### 机械与能源工程系  
| 姓名 | 邮箱 |
| :--- | :--- |
| [教师姓名](链接) | 邮箱地址 |
```
"""
            else:
                specific_requirements = f"""
**专门处理** (单系教师通讯录):
- 保持系别标题为 ### 三级标题 (不能超过 {'#' * recommended_max_level})
- 严格保持表格格式
- 保持所有教师信息完整
- 不要创建额外的子标题
"""
        
        elif strategy == "联系方式表格":
            specific_requirements = f"""
**专门处理** (联系方式表格):
- 保持原有的表格结构和格式
- 如果有系别分组，保持分组标题不超过 {'#' * recommended_max_level}
- 表格格式必须是 | 姓名 | 邮箱 |
- 不要创建过多的层级嵌套
"""
        
        elif strategy == "通讯录信息":
            specific_requirements = f"""
**专门处理** (通讯录信息):
- 按逻辑分组整理联系信息，但标题不超过 {'#' * recommended_max_level}
- 保持表格格式的一致性
- 突出重要的联系方式
- 避免过深的层级结构
"""
        
        else:
            specific_requirements = f"""
**通用处理**:
- 保持内容的原有结构，标题不超过 {'#' * recommended_max_level}
- 如果有表格，保持表格格式
- 根据内容逻辑适当分组，但避免过深层级
- 确保所有内容都有合理的归属
"""
        
        return f"""
已知这份内容的**归属大类是：{main_topic_tag}**，内容类型为**{strategy}**。
请在此认知下，将以下【原始内容】按要求格式化。

**原始内容**:
---
{content}
---

{base_requirements}

{specific_requirements}

请直接输出格式化后的内容：
"""

    def _analyze_content_header_levels(self, content: str) -> int:
        """
        分析内容中现有的标题层级
        """
        header_matches = re.findall(r'^(#{1,6})\s+', content, re.MULTILINE)
        if not header_matches:
            return 2  # 默认二级标题
        
        max_level = max(len(match) for match in header_matches)
        return max_level

    def _get_generic_structure_prompt(self, content: str) -> str:
        """
        【新增】通用结构化prompt，用于没有明确归属的内容
        """
        return f"""
请将以下【原始内容】转换为结构化的 Markdown 格式。

**原始内容**:
---
{content}
---

**要求**:
1. 添加适当的标题层级，优先使用 ## (二级) 和 ### (三级) 标题
2. 保持内容的逻辑结构和完整性
3. 如果内容被截断，请基于已有部分创建合理的结构
4. 章节标题应该是具体、描述性的内容名称，避免使用过于通用的词汇
5. 对于表格数据，保持原有格式
6. 直接输出格式化后的内容

请直接输出格式化后的内容：
"""


    def _generate_metadata(self, title: str, content: str, source: str, section_number: str) -> Dict:
        """为新创建的章节生成元数据字典。"""
        content_hash = hashlib.md5(content.encode('utf-8')).hexdigest()
        chunk_id = f"{section_number}-{content_hash[:8]}"
        
        # 尝试从章节号推断主分类
        top_level_number = section_number.split('.')[0]
        main_topic_tag = self.integrator.TOP_LEVEL_SECTIONS_MAP.get(top_level_number, "未知分类")

        return {
            'title': title,
            'chunk_id': chunk_id,
            'section_number': section_number,
            'main_topic_tag': main_topic_tag,
            'source': source,
            'content_hash': content_hash
        }            
    def _clean_markdown_content(self, text: str) -> str:
        """一个通用的Markdown清理函数，移除格式化标记。"""
        if not isinstance(text, str):
            return ""
        # 移除标题
        text = re.sub(r'^#{1,6}\s+.*?\n', '', text, flags=re.MULTILINE)
        # 移除加粗、斜体
        text = re.sub(r'(\*\*|__)(.*?)(\1)', r'\2', text)
        text = re.sub(r'(\*|_)(.*?)(\1)', r'\2', text)
        # 移除链接，保留链接文本
        text = re.sub(r'\[(.*?)\]\(.*?\)', r'\1', text)
        # 移除图片
        text = re.sub(r'!\[.*?\]\(.*?\)', '', text)
        # 移除行内代码
        text = re.sub(r'`(.*?)`', r'\1', text)
        # 移除列表标记
        text = re.sub(r'^\s*[\*\-\+]\s+', '', text, flags=re.MULTILINE)
        text = re.sub(r'^\s*\d+\.\s+', '', text, flags=re.MULTILINE)
        # 移除引用块标记
        text = re.sub(r'^\s*>\s?', '', text, flags=re.MULTILINE)
        # 移除分隔线
        text = re.sub(r'^\s*[-*_]{3,}\s*$', '', text, flags=re.MULTILINE)
        return text.strip()    

    def extract_chunks_from_doc(self) -> List[Dict]:
        try:
            with open(self.master_doc_path, 'r', encoding='utf-8') as f:
                lines = f.readlines()
        except FileNotFoundError:
            return []
        except AttributeError:
            self._log("❌ Chunker needs 'self.master_doc_path' to be set.", "ERROR")
            return []

        structure = self.service.parser._get_document_structure(lines)
        all_chunks = []
        CHUNK_SIZE_LIMIT = 128 
        number_to_title_map = {s['number']: s['title'] for s in structure}
        
        self._log(f"  - 正在从文档结构中提取所有知识块...", "INFO")

        for i, section in enumerate(structure):
            content_start_line, content_end_line = self.service.parser._get_section_own_content_indices(lines, structure, i)
            
            original_content_text = ""
            if content_start_line != -1 and content_start_line < content_end_line:
                original_content_text = "".join(lines[content_start_line:content_end_line]).strip()
            
            if not original_content_text or not original_content_text.strip():
                continue
            
            content_parts = []
            if original_content_text == "> 待补充...": 
                content_parts = ["> 待补充..."]
            elif len(original_content_text) <= CHUNK_SIZE_LIMIT: 
                content_parts = [original_content_text]
            else:
                if '|' in original_content_text and '---' in original_content_text:
                    content_lines = original_content_text.split('\n')
                    current_part, header = "", ""
                    if len(content_lines) > 2: 
                        header = content_lines[0] + '\n' + content_lines[1]
                    for line in content_lines[2:]:
                        if not line.strip() or '---' in line: 
                            continue
                        if len(current_part) + len(line) + 1 > CHUNK_SIZE_LIMIT and current_part: 
                            content_parts.append(current_part)
                            current_part = ""
                        if not current_part and header: 
                            current_part = header
                        current_part += "\n" + line
                    if current_part and current_part != header: 
                        content_parts.append(current_part)
                else:
                    sentences = nltk.sent_tokenize(original_content_text)
                    current_part = ""
                    for sentence in sentences:
                        if len(current_part) + len(sentence) + 1 > CHUNK_SIZE_LIMIT and current_part: 
                            content_parts.append(current_part.strip())
                            current_part = ""
                        current_part += (" " if current_part else "") + sentence
                    if current_part: 
                        content_parts.append(current_part.strip())

            title = section['title']
            section_number = section['number']
            top_level_number = section_number.split('.')[0]
            
            default_topic = self.TOP_LEVEL_SECTIONS[0] if self.TOP_LEVEL_SECTIONS else "1. 建筑与设施"
            main_topic_tag = self.integrator.TOP_LEVEL_SECTIONS_MAP.get(top_level_number, default_topic)
            path_parts = []
            num_parts = section_number.split('.')
            for j in range(len(num_parts)):
                parent_num = '.'.join(num_parts[:j+1])
                if parent_title := number_to_title_map.get(parent_num): 
                    path_parts.append(parent_title)
            full_path_str = " -> ".join(path_parts)

            if content_parts:
                self._log(f"    - 正在处理章节 '{section_number} {title}'，生成 {len(content_parts)} 个知识块...", "DEBUG")

            for j, part_content in enumerate(content_parts):
                if not part_content or not part_content.strip(): 
                    continue
                part_num = j + 1
                is_sub_chunk = len(content_parts) > 1
                sub_title = f"{title} (部分 {part_num}/{len(content_parts)})" if is_sub_chunk else title
                content_hash = hashlib.md5(part_content.encode('utf-8')).hexdigest()
                chunk_id = f"{section_number}-part{part_num}-{content_hash[:8]}" if is_sub_chunk else f"{section_number}-{content_hash[:8]}"
                
                pure_text_for_keywords = self._clean_markdown_content(part_content)
                keywords_list = self.integrator._extract_keywords_for_storage(pure_text_for_keywords)
                
                embedding_content = (f"[METADATA START]\n完整路径: {full_path_str}\n章节标题: {title}\n章节编号: {section_number}\n所属大类: {main_topic_tag}\n当前部分: {part_num}/{len(content_parts)}\n[METADATA END]\n\n[CONTENT START]\n{self._clean_markdown_content(part_content)}\n[CONTENT END]")
                metadata = section.get('metadata', {}).copy()
                metadata.update({
                    'title': sub_title, 'chunk_id': chunk_id, 'section_number': section_number, 
                    'main_topic_tag': main_topic_tag, 'full_path': full_path_str, 
                    'raw_content': part_content,
                    'content_status': 'placeholder' if part_content == "> 待补充..." else 'complete',
                    'keywords': ", ".join(keywords_list)
                })

                all_chunks.append({"id": chunk_id, "content": embedding_content, "metadata": metadata})
        
        self._log(f"  - ✅ 知识块提取完成，共生成 {len(all_chunks)} 个块。", "SUCCESS")
        return all_chunks