import re
from typing import List, Dict, Any, Optional, Tuple
from thefuzz import fuzz
import os
class MarkdownModifier:
    def __init__(self, integrator, parser, normalizer, chunker):
        self.integrator = integrator
        self._log = self.integrator._log
        self.config = self.integrator.config
        self.llm_service = self.integrator.llm_service
        self.TOP_LEVEL_SECTIONS = self.integrator.TOP_LEVEL_SECTIONS
        self.prompts = self.integrator.prompts
        self.parser = parser
        self.normalizer = normalizer
        self.chunker = chunker
        self.service = None

    def set_service(self, service):
        self.service = service

    def _apply_plan_to_lines(self, lines: List[str], plan: Dict, title: str, content: str, source: str) -> Tuple[List[str], Optional[Dict], Optional[str], Optional[str], bool]:
            """
            - 核心修改: 修正了候选章节的筛选逻辑。不再只查找直接子章节，而是查找所有
                        后代章节，从而允许LLM规划的路径可以“跳级”，显著提升路径匹配的鲁棒性。
            """
            is_archive = plan.get("is_archive", False)
            raw_path = plan.get("path")

            # --- 路径验证 ---
            validated_path = []
            if isinstance(raw_path, list):
                for item in raw_path:
                    if isinstance(item, str) and item.strip() and '#' not in item and len(item) < 100:
                        validated_path.append(item.strip())
            
            if not validated_path:
                self._log(f"  - ❌ [路径验证] LLM返回的路径无效或为空: {raw_path}，已中止处理。", "ERROR")
                return lines, None, None, None, False
            
            path = self.normalizer._sanitize_title_path(validated_path)

            if len(path) > 5: # 适当放宽层级限制
                self._log(f"  - ⚠️ 路径层级过深，截断为前5级: {path[:5]}", "WARNING")
                path = path[:5]

            final_title = path[-1]
            path_to_ensure = path[:-1]
            
            current_lines = list(lines)
            parent_section_number = ""
            parent_level = 0 # 初始父层级设为0（文档根）
            structure = self.parser._get_document_structure(current_lines)
            
            parent_was_newly_created = False

            # --- 逐级确保路径存在 ---
            for i, path_title in enumerate(path_to_ensure):
                
                # 【【【核心修改：放宽候选章节的筛选逻辑】】】
                if parent_section_number:
                    # 如果有父章节，则在所有后代章节中（层级更深）寻找
                    candidates = [
                        s for s in structure 
                        if s.get('number', '').startswith(parent_section_number + '.') and s.get('level', 0) > parent_level
                    ]
                else:
                    # 如果没有父章节，则在所有顶级章节中寻找
                    candidates = [s for s in structure if '.' not in s.get('number', '')]
                # 【【【修改结束】】】

                found_section = None
                if is_archive:
                    self._log(f"  - 🎯 [路径检查] 归档任务启用【精确匹配】模式 for '{path_title}'", "DEBUG")
                    found_section = self._find_exact_match_for_path(path_title, candidates)
                else:
                    self._log(f"  - 〰️ [路径检查] 常规任务启用【模糊匹配】模式 for '{path_title}'", "DEBUG")
                    found_section = self._find_best_fuzzy_match(path_title, candidates)

                if found_section:
                    parent_section_number = found_section['number']
                    parent_level = found_section['level']
                    parent_was_newly_created = False
                else:
                    # --- 如果未找到匹配章节，则创建新章节 ---
                    SIMILARITY_THRESHOLD_FOR_MERGE = 85
                    best_match_section = None
                    highest_score = 0
                    normalized_path_title_to_create = self.normalizer._normalize_title(path_title)

                    for candidate in candidates:
                        score = fuzz.token_sort_ratio(normalized_path_title_to_create, self.normalizer._normalize_title(candidate['title']))
                        if score > highest_score:
                            highest_score = score
                            best_match_section = candidate
                    
                    if not is_archive and best_match_section and highest_score >= SIMILARITY_THRESHOLD_FOR_MERGE:
                        self._log(f"  - 🔄 [路径智能合并] 计划创建的路径 '{path_title}' 与现有路径 '{best_match_section['title']}' 高度相似 (相似度: {highest_score}%)。", "INFO")
                        parent_section_number = best_match_section['number']
                        parent_level = best_match_section['level']
                        parent_was_newly_created = False
                        continue 
                    
                    self._log(f"  - 🏗️ 路径 '{path_title}' 未找到，将自动创建...", "INFO")
                    # 创建新章节时，层级是父层级+1
                    target_level_to_create = parent_level + 1
                    new_number = self._get_next_available_number(structure, parent_section_number, target_level_to_create)
                    insertion_point = self.parser._find_insertion_point(current_lines, structure, parent_section_number, target_level_to_create)
                    
                    if insertion_point == -1: return lines, None, None, None, False
                        
                    header_hashes = '#' * target_level_to_create
                    new_section_block = self._create_clean_section_block(header_hashes, new_number, path_title, content=None)

                    current_lines[insertion_point:insertion_point] = new_section_block
                    
                    parent_was_newly_created = True
                    structure = self.parser._get_document_structure(current_lines) # 重新解析结构
                    parent_section_number = new_number
                    parent_level = target_level_to_create
            
            # --- “叶子节点升级”逻辑 ---
            if parent_section_number:
                parent_section = next((s for s in structure if s.get('number') == parent_section_number), None)
                
                if parent_section and not self.parser._has_direct_children(parent_section, structure) and not parent_was_newly_created:
                    start_idx, end_idx = self.parser._get_block_indices(structure, parent_section_number)
                    original_parent_content_lines = [line for line in current_lines[start_idx+1:end_idx]]
                    parent_content = "".join(original_parent_content_lines).strip()

                    has_meaningful_content = parent_content and "&nbsp;" not in parent_content and "> 待补充..." not in parent_content
                    if has_meaningful_content:
                        self._log(f"  - 🌱 检测到叶子节点 '{parent_section['title']}' 需要升级为父节点...", "INFO")
                        
                        llm_generated_title = self.chunker._generate_overview_title_with_llm(parent_section['title'], parent_content)
                        first_child_title = llm_generated_title or f"{parent_section['title']}概述"
                        
                        first_child_level = parent_section['level'] + 1
                        first_child_number = self._get_next_available_number(structure, parent_section_number, first_child_level)
                        
                        self._log(f"    - 派生新章节 '{first_child_number} {first_child_title}' 以保留原有内容。", "DEBUG")
                        header_hashes = '#' * first_child_level
                        new_child_block = self._create_clean_section_block(header_hashes, first_child_number, first_child_title, parent_content)

                        content_start_line = start_idx + 1
                        del current_lines[content_start_line:end_idx]
                        current_lines[content_start_line:content_start_line] = new_child_block
                        
                        structure = self.parser._get_document_structure(current_lines)

            # --- 创建最终的目标章节 ---
            final_level = parent_level + 1
            new_number = self._get_next_available_number(structure, parent_section_number, final_level)
            
            insertion_point = self.parser._find_insertion_point(current_lines, structure, parent_section_number, final_level)
            if insertion_point == -1: return lines, None, None, None, False

            normalized_content = self.normalizer._normalize_markdown_content(content, final_level, final_title)
            header_hashes = '#' * final_level
            
            new_metadata = self._generate_metadata(final_title, normalized_content, source, new_number) 
            
            new_section_block = self._create_clean_section_block(header_hashes, new_number, final_title, normalized_content)

            current_lines[insertion_point:insertion_point] = new_section_block
            
            self._log(f"  - ✅ 成功在行 {insertion_point} 创建章节 {new_number} '{final_title}'", "SUCCESS")
            
            return current_lines, new_metadata, None, new_metadata.get('chunk_id'), True

    def _replace_section_content(self, section_number: str, new_content: str, source: str, lines: List[str], new_title: Optional[str] = None) -> Tuple[List[str], bool]:
                """
                修复内容替换逻辑，确保更新时也能正确降级内部标题，并传递标题用于去重。
                """
                structure = self.parser._get_document_structure(lines)
                target_section = next((s for s in structure if s.get('number') == section_number), None)
                
                if not target_section:
                    self._log(f"⚠️ 替换失败：目标章节 {section_number} 不存在。", "ERROR")
                    return lines, False
                
                start_idx = target_section.get('start_line', 0)
                end_idx = target_section.get('end_line', len(lines)-1) + 1
                
                final_title = new_title if new_title is not None else target_section.get('title', '无标题')
                
                level = target_section.get('level', 2)
                header_hashes = '#' * level
                

                normalized_content = self.normalizer._normalize_markdown_content(new_content, level, final_title)

                
                new_block_lines = self._create_clean_section_block(header_hashes, section_number, final_title, normalized_content)
                
                updated_lines = lines[:start_idx] + new_block_lines + lines[end_idx:]
                
                self._log(f"✅ 章节 '{section_number}' 已被规范化内容更新。", "SUCCESS")
                return updated_lines, True    

    def _rename_section_in_lines(self, lines: List[str], section_number: str, new_title: str) -> Tuple[List[str], bool]:
        """
        在内存中的行列表中，重命名指定章节的标题。
        """
        structure = self.parser._get_document_structure(lines)
        target_section = next((s for s in structure if s.get('number') == section_number), None)
        
        if not target_section:
            self._log(f"❌ 重命名失败：在文档中未找到章节 '{section_number}'", "ERROR")
            return lines, False

        line_index = target_section.get('start_line', -1)
        if line_index == -1:
            return lines, False
            
        original_line = lines[line_index]
        
        pattern = re.compile(r"^(#+\s+" + re.escape(section_number) + r"\s+)(.*)$")
        match = pattern.match(original_line)
        
        if match:
            new_line = match.group(1) + new_title.strip() + "\n"
            lines[line_index] = new_line
            self._log(f"✅ 章节 '{section_number}' 的标题已在内存中更新为 '{new_title}'", "SUCCESS")
            return lines, True
        
        self._log(f"❌ 重命名失败：无法匹配章节 '{section_number}' 的标题行格式。", "ERROR")
        return lines, False

    def _create_clean_section_block(self, header_hashes: str, number: str, title: str, content: Optional[str]) -> List[str]:
        """
        创建格式清洁的章节块。
        - 核心修复: 将空内容的占位符从 `&nbsp;` 统一为 `> 待补充...`，提升可读性和一致性。
        """
        block = []
        
        block.append(f"{header_hashes} {number} {title}\n")
        
        if content:
            cleaned_content = self.normalizer.strip_markdown_headers(content).strip()
        else:
            cleaned_content = ""

        if cleaned_content:
            block.append(cleaned_content)
            if not cleaned_content.endswith('\n'):
                block.append('\n')
        else:
            # 【【【核心修改】】】
            block.append("> 待补充...\n")
            
        block.append("\n")
        
        return block        

    def _renumber_sections(self, lines: List[str]) -> Tuple[List[str], Dict[str, str]]:
        """
        重新为文档中的所有章节分配合理的、连续的编号。
        - 核心修改: 函数签名和返回值已更改。现在除了返回更新后的行列表（new_lines），
                    还会返回一个记录了所有编号变更的字典（number_map），格式为 { '旧编号': '新编号' }。
                    这个映射是实现高效增量同步的关键。
        """
        self._log("  - 🔢 开始执行章节重新编号...", "DEBUG")
        structure = self.parser._get_document_structure(lines)
        if not structure:
            return lines, {}

        structure_to_renumber = [s for s in structure if s.get('number') != '0']
        
        new_lines = list(lines)
        parent_stack = [] 
        counters = {"root": 1}
        
        number_map = {}

        for section in structure_to_renumber:
            level = section.get('level', 1)
            start_line = section.get('start_line', -1)
            title = section.get('title', '')
            old_number = section.get('number', '')

            if start_line == -1 or not old_number:
                continue
            
            while parent_stack and parent_stack[-1]['level'] >= level:
                parent_stack.pop()
            
            parent_number = parent_stack[-1]['new_number'] if parent_stack else ""
            
            counter_key = parent_number if parent_number else "root"
            if counter_key not in counters:
                counters[counter_key] = 1
            
            current_count = counters[counter_key]
            new_number = f"{parent_number}.{current_count}" if parent_number else str(current_count)
            
            if old_number != new_number:
                number_map[old_number] = new_number
            
            counters[counter_key] += 1
            parent_stack.append({'level': level, 'new_number': new_number})

            if old_number != new_number:
                original_line = new_lines[start_line]
                header_pattern = r'^(#+)\s+([0-9\.]*\s*)?(.*)'
                match = re.match(header_pattern, original_line)
                if match:
                    hashes = match.group(1)
                    title_text = match.group(3).strip()
                    new_line = f"{hashes} {new_number} {title_text}\n"
                    new_lines[start_line] = new_line
                    self._log(f"    - 重新编号: '{old_number} {title}' -> '{new_number} {title}'", "DEBUG")
        
        return new_lines, number_map    



    def _is_content_meaningful(self, content: str) -> bool:
        """
        增强版内容有意义性检查，特别针对表格数据进行优化
        """
        if not content or not isinstance(content, str):
            return False
        
        content = content.strip()
        if len(content) < 10:  
            return False

        def is_table_content(text: str) -> bool:
            """检测是否为有数据的表格内容（空表格返回False）"""
            lines = text.split('\n')
            
            pipe_lines = [line for line in lines if '|' in line and line.strip()]
            if len(pipe_lines) >= 2: 
                separator_lines = [line for line in pipe_lines if set(line.strip()) <= set('|-: ')]
                
                if separator_lines:
                    data_lines = [line for line in pipe_lines if line not in separator_lines]
                    return _has_meaningful_table_data(data_lines)
                
                if len(pipe_lines) >= 3:
                    return _has_meaningful_table_data(pipe_lines)
            
            plus_lines = [line for line in lines if '+' in line and '-' in line]
            if len(plus_lines) >= 2:
                data_lines = [line for line in lines if '|' in line and not ('+' in line and '-' in line)]
                return _has_meaningful_table_data(data_lines)
            
            numeric_content_lines = 0
            for line in lines:
                if line.strip():
                    if any(char.isdigit() for char in line) or any(grade in line for grade in ['A+', 'A-', 'B+', 'B-', 'C+', 'C-', 'D+', 'D-', 'F']):
                        numeric_content_lines += 1
            
            non_empty_lines = len([line for line in lines if line.strip()])
            if non_empty_lines > 0 and numeric_content_lines / non_empty_lines > 0.5:
                return True
            
            return False
        
        def _has_meaningful_table_data(table_lines: list) -> bool:
            """检查表格行是否包含有意义的数据"""
            if not table_lines:
                return False
            
            meaningful_data_count = 0
            
            for line in table_lines:
                cells = [cell.strip() for cell in line.split('|') if cell.strip()]
                
                meaningful_cells = 0
                for cell in cells:
                    if cell and len(cell) > 0:
                        content = re.sub(r'[|\-+: ]', '', cell).strip()
                        if content: 
                            meaningful_cells += 1
                
                if meaningful_cells > 1:
                    meaningful_data_count += 1
            
            return meaningful_data_count >= 2
        
        if is_table_content(content):
            return True
        
        def has_structured_data(text: str) -> bool:
            """检测其他结构化数据特征"""
            url_count = len(re.findall(r'https?://\S+', text))
            if url_count >= 3:  
                return True
            
            list_lines = len(re.findall(r'^\s*[-*+]\s+\S+', text, re.MULTILINE))
            numbered_lines = len(re.findall(r'^\s*\d+\.\s+\S+', text, re.MULTILINE))
            if list_lines >= 3 or numbered_lines >= 3:
                return True
            
            return False
        
        if has_structured_data(content):
            return True
        
        clean_content = re.sub(r'[#*`\[\]()_~]', '', content)
        clean_content = re.sub(r'https?://\S+', '', clean_content)
        clean_content = re.sub(r'\s+', ' ', clean_content).strip()
        
        if len(clean_content) < 20:
            return False
        
        chinese_chars = len(re.findall(r'[\u4e00-\u9fff]', clean_content))
        english_words = len(re.findall(r'\b[a-zA-Z]+\b', clean_content))
        
        meaningful_chars = chinese_chars + english_words * 2 
        
        if meaningful_chars < 15:
            return False
        
        unique_chars = len(set(clean_content.replace(' ', '')))
        if len(clean_content) > 50 and unique_chars < 8: 
            return False
        
        return True
    def _create_initial_handbook_content(self) -> str:
        """
        【修改后】从模板文件 'template.md' 读取初始手册内容。
        """
        try:
            # --- START: 核心修改 ---
            # self.integrator.app_path 指向 RAG_Service 文件夹
            template_path = os.path.join(self.integrator.app_path, 'template.md')
            # --- END: 核心修改 ---
            
            self._log(f"  - 正在从模板文件 '{template_path}' 读取初始内容...", "INFO")
            
            if not os.path.exists(template_path):
                error_msg = f"❌ 严重错误: 模板文件 'template.md' 在路径 '{template_path}' 未找到！无法执行恢复操作。"
                self._log(error_msg, "CRITICAL")
                return f"# 恢复失败\n\n{error_msg}"

            with open(template_path, 'r', encoding='utf-8') as f:
                content = f.read()
            
            self._log("  - ✅ 模板内容读取成功。", "SUCCESS")
            return content

        except Exception as e:
            error_msg = f"❌ 严重错误: 读取模板文件 'template.md' 时发生未知错误: {e}"
            self._log(error_msg, "CRITICAL")
            return f"# 恢复失败\n\n{error_msg}"
    def _get_next_available_number(self, structure: List[Dict], parent_number: str, level: int) -> str:
        """
        【V4 健壮修复版】获取下一个可用的章节编号。
        """
        if parent_number and parent_number.strip(): 
            parent_prefix = parent_number + '.'
            siblings = [
                s for s in structure
                if s['level'] == level and s['number'].startswith(parent_prefix)
            ]
        else:

            siblings = [s for s in structure if s['level'] == level and '.' not in s['number']]

        if not siblings:
            return f"{parent_number}.1" if parent_number and parent_number.strip() else "1"
        else:
            def natural_sort_key(item):
                try:
                    return tuple(map(int, item['number'].split('.')))
                except (ValueError, AttributeError):
                    return (float('inf'),) 
            
            siblings.sort(key=natural_sort_key)
            
            last_number_str = siblings[-1]['number']
            last_number_parts = last_number_str.split('.')
            last_number_parts[-1] = str(int(last_number_parts[-1]) + 1)
            
            return ".".join(last_number_parts)
        
    def _find_exact_match_for_path(self, path_title: str, candidates: List[Dict]) -> Optional[Dict]:
        """
        【V2 - 真正精确版】为路径规划专门设计的、严格的精确匹配函数。
        - 核心修复: 移除了 _normalize_title 的调用，改为执行不区分大小写的直接字符串比较。
                      这可以防止 '2024年' 被错误地匹配到 '2025年'。
        """
        # 清理输入标题中的前后空格并转为小写，用于不区分大小写的比较
        clean_path_title = path_title.strip().lower()
        
        for section in candidates:
            # 对候选章节的标题也做同样的处理
            section_title = section.get('title', '').strip().lower()
            
            # 执行直接的、不区分大小写的字符串比较
            if section_title == clean_path_title:
                self._log(f"  - 🎯 [路径检查-精确模式] 匹配成功: '{path_title}' -> '{section['title']}'", "DEBUG")
                return section
                
        self._log(f"  - ❌ [路径检查-精确模式] 未找到与 '{path_title}' 精确匹配的章节", "DEBUG")
        return None    

    def _find_best_fuzzy_match(self, path_title: str, candidates: List[Dict]) -> Optional[Dict]:
        """
        【优化建议】使用更严格的模糊匹配策略。
        """
        SIMILARITY_THRESHOLD = 90  # 提高阈值

        best_match_section = None
        highest_score = 0

        normalized_path_title = self.normalizer._normalize_title(path_title)

        # 步骤1：优先进行精确匹配
        for section in candidates:
            if normalized_path_title == self.normalizer._normalize_title(section['title']):
                self._log(f"  - 🔎 精确匹配成功: '{path_title}' -> '{section['title']}'", "DEBUG")
                return section

        # 步骤2：如果精确匹配失败，再进行模糊匹配
        for section in candidates:
            # 【修改】弃用 partial_ratio，它过于宽松
            score1 = fuzz.ratio(normalized_path_title, self.normalizer._normalize_title(section['title']))
            score2 = fuzz.token_sort_ratio(normalized_path_title, self.normalizer._normalize_title(section['title']))

            final_score = max(score1, score2)

            if final_score > SIMILARITY_THRESHOLD and final_score > highest_score:
                highest_score = final_score
                best_match_section = section

        if best_match_section:
            self._log(f"  - 🔎 模糊匹配成功: '{path_title}' -> '{best_match_section['title']}' (相似度: {highest_score}%)", "DEBUG")
        else:
            self._log(f"  - ❌ 匹配失败: '{path_title}' 未找到相似度超过{SIMILARITY_THRESHOLD}%的候选章节", "DEBUG")

        return best_match_section
    
    def _generate_metadata(self, title: str, content: str, source: str, section_number: str) -> Dict:
        """为新创建的章节生成元数据字典"""
        import hashlib
        from datetime import datetime
        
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
            'content_hash': content_hash,
            'last_updated': datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            'content_status': 'placeholder' if content.strip() == "> 待补充..." else 'complete'
        }    
    def is_valid_section_title(self, title: str) -> bool:
        """判断是否为有效的章节标题"""
        if not title or len(title.strip()) < 2:
            return False
        
        title_lower = title.lower().strip()
        
        invalid_patterns = [
            r'^归属大类[：:]',
            r'\.edu\.cn$',
            r'^https?://',
            r'^[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$',
            r'^技术支持',
            r'^联系我们$',
            r'^更多信息',
            r'^相关链接',
            r'^\d{4}年\d{1,2}月',
        ]
        
        for pattern in invalid_patterns:
            if re.search(pattern, title_lower):
                return False
        
        generic_words = [
            '联系方式', '电话号码', '邮箱地址', '更多信息', 
            '相关链接', '详细信息', '通讯录', '联系电话'
        ]
        
        if title_lower in [word.lower() for word in generic_words]:
            return False
        
        return True    