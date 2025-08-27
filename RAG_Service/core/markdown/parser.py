import re
import os
import json
from thefuzz import fuzz
from typing import List, Dict, Tuple, Optional

class MarkdownParser:
    def __init__(self, integrator): 
        """
        MarkdownProcessor 服务的构造函数。
        通过传入主 integrator 实例来获取所有需要的依赖（如配置、日志、LLM服务等）。
        """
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

    def _get_document_structure(self, lines: List[str]) -> List[Dict]:
            """
            从文档行列表中提取结构化章节信息。
            """
            structure = []
            header_pattern = re.compile(r'^(#+)\s+([0-9\.]*\s*)?(.*)')
            
            headers = []
            seen_numbers = set() 

            for i, line in enumerate(lines):
                match = header_pattern.match(line)
                if match:
                    level = len(match.group(1))
                    number_str = (match.group(2) or "").strip()
                    title_str = (match.group(3) or "").strip()
                    
                    if not title_str or not number_str:
                        continue

                    if number_str in seen_numbers:
                        self._log(f"⚠️ [结构警告] 在第 {i+1} 行发现重复的章节编号: '{number_str} {title_str}'。此重复章节将被忽略。", "WARNING")
                        continue
                    seen_numbers.add(number_str)

                    headers.append({
                        'level': level,
                        'number': number_str,
                        'title': title_str,
                        'start_line': i
                    })

            if not headers:
                return [{'level': 1, 'number': '', 'title': '文档内容', 'full_path': '文档内容', 'start_line': 0, 'end_line': len(lines) - 1, 'index': 0}]

            first_header_start = headers[0]['start_line']
            if first_header_start > 0:
                pre_content = "".join(lines[:first_header_start]).strip()
                if pre_content:
                    structure.append({
                        'level': 1,
                        'number': '0',
                        'title': '前言',
                        'full_path': '前言',
                        'start_line': 0,
                        'end_line': first_header_start - 1,
                    })
            
            for i, header_info in enumerate(headers):
                current_level = header_info['level']
                end_line = len(lines) - 1

                for j in range(i + 1, len(headers)):
                    next_header_info = headers[j]
                    if next_header_info['level'] <= current_level:
                        end_line = next_header_info['start_line'] - 1
                        break
                
                structure.append({
                    'level': header_info['level'],
                    'number': header_info['number'],
                    'title': header_info['title'],
                    'start_line': header_info['start_line'],
                    'end_line': end_line,
                })

            for i, section in enumerate(structure):
                section['index'] = i
                path_nodes = [section['title']]
                current_level = section['level']
                for j in range(i - 1, -1, -1):
                    parent_candidate = structure[j]
                    if parent_candidate['level'] < current_level:
                        path_nodes.insert(0, parent_candidate['title'])
                        current_level = parent_candidate['level']
                    if current_level <= 1:
                        break
                section['full_path'] = " -> ".join(path_nodes)
                
            return structure      

    def _get_section_own_content_indices(self, lines: List[str], structure: List[Dict], section_index: int) -> Tuple[int, int]:
        """获取指定章节自身内容的边界，不包括子章节内容。"""
        if section_index < 0 or section_index >= len(structure):
            return -1, -1
            
        section = structure[section_index]
        section_level = section.get('level', 0)
        start_idx = section.get('start_line', -1)
        
        if start_idx == -1: return -1, -1
        
        end_idx = len(lines)
        for j in range(section_index + 1, len(structure)):
            next_section = structure[j]
            if next_section.get('level', 0) <= section_level:
                end_idx = next_section.get('start_line', len(lines))
                break
        
        content_start_line = start_idx + 1
        if content_start_line < end_idx and content_start_line < len(lines):
            line_content = lines[content_start_line].strip()
            if line_content.startswith('{') and line_content.endswith('}'):
                content_start_line += 1

        while content_start_line < end_idx and content_start_line < len(lines) and not lines[content_start_line].strip():
            content_start_line += 1

        content_end_line = end_idx
        for j in range(section_index + 1, len(structure)):
            next_section = structure[j]
            if next_section.get('level', 0) > section_level:
                 content_end_line = next_section.get('start_line', end_idx)
                 break
            if next_section.get('level', 0) <= section_level:
                 break
        
        return content_start_line, content_end_line

    def _find_insertion_point(self, lines: List[str], structure: List[Dict], parent_number: str, new_level: int) -> int:
        """修复插入点计算逻辑"""
        if not parent_number:
            same_level_sections = [s for s in structure if s['level'] == new_level]
            if same_level_sections:
                same_level_sections.sort(key=lambda s: self._section_sort_key(s.get('number', '')))
                last_section = same_level_sections[-1]
                return last_section.get('end_line', len(lines)) + 1
            return len(lines)
        
        parent_section = next((s for s in structure if s.get('number') == parent_number), None)
        if not parent_section:
            self._log(f"⚠️ 父章节 {parent_number} 不存在", "ERROR")
            return -1
        
        parent_start = parent_section.get('start_line', 0)
        parent_end = parent_section.get('end_line', len(lines))
        
        children_in_parent = []
        for s in structure:
            if s.get('number', '').startswith(parent_number + '.'):
                s_start = s.get('start_line', 0)
                if parent_start < s_start <= parent_end:
                    children_in_parent.append(s)
        
        if children_in_parent:
            children_in_parent.sort(key=lambda s: s.get('start_line', 0))
            last_child = children_in_parent[-1]
            return last_child.get('end_line', parent_end) + 1
        else:
            return parent_start + 1          

    def _get_block_indices(self, structure: List[Dict], section_number: str) -> Tuple[int, int]:
        """
        根据章节编号，返回该章节在lines中的起止行号。
        """
        target_section = next((s for s in structure if s.get('number') == section_number), None)
        if not target_section:
            return -1, -1
        
        start_idx = target_section.get('start_line', -1)
        end_idx = target_section.get('end_line', -1) + 1

        if start_idx == -1 or end_idx == 0:
            return -1, -1

        return start_idx, end_idx        

    def _has_direct_children(self, section: Dict, doc_structure: List[Dict]) -> bool:
        """
        检查章节是否有直接子章节
        """
        section_number = section.get('number', '')
        section_level = section.get('level', 0)
        
        return any(
            s.get('number', '').startswith(section_number + '.') and 
            s.get('level', 0) == section_level + 1
            for s in doc_structure
        )


    def _find_best_matching_section(self, normalized_title: str, doc_structure: List[Dict], main_topic_tag: str) -> Optional[Dict]:
        """
        评分维度:
        1.  精确匹配得分 (最高优先级)
        2.  模糊匹配得分 (使用 ahtan / thefuzz)
        3.  上下文加权 (如果章节与预测的主题相关，则给予加分)
        """
        if not normalized_title or not doc_structure:
            return None

        candidates = []
        # 从主主题标签中提取前缀，例如从 "2. 黄页..." 提取出 "2."
        main_topic_prefix = main_topic_tag.split('.')[0] + '.' if '.' in main_topic_tag else main_topic_tag

        # 1. 遍历所有章节，为每一个章节计算一个匹配分数
        for section in doc_structure:
            section_title = self.service.normalizer._normalize_title(section.get('title', ''))
            if not section_title:
                continue

            # 计算基础分数 (综合多种模糊匹配算法)
            # token_sort_ratio 忽略单词顺序，token_set_ratio 处理单词子集匹配
            score1 = fuzz.ratio(normalized_title, section_title)
            score2 = fuzz.token_sort_ratio(normalized_title, section_title)
            base_score = max(score1, score2)

            # 如果实现了精确匹配，给予极高的分数，确保其被选中
            if section_title == normalized_title:
                base_score = 200  # 给予一个远超普通模糊匹配分数的奖励

            # 计算上下文加权
            context_boost = 1.0
            section_number = section.get('number', '')
            if section_number.startswith(main_topic_prefix):
                context_boost = 1.2  # 如果章节属于预测的主题，分数提升20%

            final_score = base_score * context_boost
            candidates.append({'section': section, 'score': final_score})

        # 2. 从所有候选中选择分数最高的
        if not candidates:
            self._log(f"  - ❌ 未找到任何可能的匹配章节: {normalized_title}", "DEBUG")
            return None

        # 按分数从高到低排序
        candidates.sort(key=lambda x: x['score'], reverse=True)
        best_match = candidates[0]

        # 3. 设置一个阈值，防止低质量的匹配
        # 精确匹配的分数是200+，模糊匹配最高是100*1.2=120
        MINIMUM_SCORE_THRESHOLD = 75 
        if best_match['score'] < MINIMUM_SCORE_THRESHOLD:
            self._log(f"  - ❌ 最高分 ({best_match['score']:.2f}) 未达到阈值 {MINIMUM_SCORE_THRESHOLD}，未找到匹配章节: {normalized_title}", "DEBUG")
            return None

        self._log(f"  - ✅ 最佳匹配找到: {best_match['section'].get('title')} -> {best_match['section'].get('number')} (综合得分: {best_match['score']:.2f})", "DEBUG")
        return best_match['section']

    def _get_document_outline(self, lines: List[str]) -> str:
        """生成包含所有【带编号】标题的完整目录。"""
        structure = self._get_document_structure(lines)
        if not structure: return "没有可识别的（带编号）标题结构。"
        toc_lines = [f"{'  ' * (s.get('level', 2) - 2)}- {s.get('number')} {s.get('title')}" for s in structure]
        return "\n".join(toc_lines)

    def parse_text_outline_to_json(self, text_outline: str) -> dict:
        """将基于缩进的文本大纲解析为层级化的JSON对象。"""
        lines = text_outline.strip().split('\n')
        root = {"title": "南科手册plus", "number": "🧠", "children": []}
        node_stack = [(root, -1)]
        
        for line in lines:
            if not line.strip(): continue
            stripped_line = line.lstrip(' ')
            indentation = len(line) - len(stripped_line)
            level = indentation // 2
            
            content = stripped_line.lstrip('- ').strip()
            num_match = re.match(r"^([0-9]+(?:\.[0-9]+)*)\s+(.*)", content)
            number, title = (num_match.group(1), num_match.group(2).strip()) if num_match else ("", content.strip())

            new_node = {"title": title, "number": number, "children": []}
            while len(node_stack) > 1 and node_stack[-1][1] >= level:
                node_stack.pop()
            node_stack[-1][0]["children"].append(new_node)
            node_stack.append((new_node, level))
        return root

    def _generate_and_save_outline(self):
        """读取主文档，生成文本大纲，并保存为JSON。"""
        self._log("--- 正在生成并转换导航式大纲... ---", "INFO")
        try:
            # 从 integrator 获取路径
            master_doc_path = self.integrator.master_doc_path
            outline_path = self.integrator.outline_path
            
            with open(master_doc_path, 'r', encoding='utf-8') as f:
                lines = f.readlines()
            
            text_outline = self._get_document_outline(lines)
            json_outline = self.parse_text_outline_to_json(text_outline)
            
            with open(outline_path, 'w', encoding='utf-8') as outf:
                json.dump(json_outline, outf, ensure_ascii=False, indent=2)
            self._log(f"大纲已成功生成并保存到 {outline_path}。", "SUCCESS")
        except Exception as e:
            self._log(f"生成/保存大纲时出错: {e}", "ERROR")

    def _split_document_by_headers(self, content: str, split_level: int = 2, is_first_chunk: bool = False) -> List[Dict]:
        """
        【V21 - 内容保留修复版】重构文档拆分逻辑，确保父章节下的内容不丢失。
        - 解决了父章节内容在“升级”为父节点时丢失的核心问题。
        """
        if not content or not content.strip():
            return []

        # 自动寻找最佳分割层级
        for level_to_try in range(split_level, 6):
            header_pattern = re.compile(r'^(#{' + str(level_to_try) + r'})\s+(.+)$', re.MULTILINE)
            matches = list(header_pattern.finditer(content))
            if matches:
                self._log(f"  - 智能分析确定最佳分割层级: {level_to_try}", "INFO")
                break
        else:
            self._log(f"  - ⚠️ 在层级 {split_level}-5 中均未找到标题，将整个内容视为一个块。", "WARNING")
            title = self._extract_main_title_from_content(content) or "文档摘要"
            return [{'title': title, 'content': content, 'level': split_level}]

        sections = []
        first_match_start = matches[0].start()
        pre_content = content[:first_match_start].strip()

        # 处理文档的“前言”部分
        if is_first_chunk and pre_content:
            pre_title = self._extract_main_title_from_content(pre_content) or "文档引言"
            self._log(f"  - 发现并处理文档前言部分，命名为: '{pre_title}'", "INFO")
            sections.append({'title': pre_title, 'content': pre_content, 'level': 1})

        # 【【【核心修复区：确保父章节内容不丢失】】】
        for i, match in enumerate(matches):
            start_pos = match.start()
            end_pos = matches[i + 1].start() if i + 1 < len(matches) else len(content)
            
            block_title = match.group(2).strip()
            block_level = len(match.group(1))

            # 提取从当前标题到下一个同级标题之间的所有内容
            full_block_content = content[start_pos:end_pos].strip()

            # 在这个完整块中，查找第一个子标题
            sub_header_pattern = re.compile(r'^(#{' + str(block_level + 1) + r'})\s+', re.MULTILINE)
            sub_match = sub_header_pattern.search(full_block_content, len(match.group(0))) # 从标题行之后开始搜索

            parent_content = ""
            if sub_match:
                # 如果找到了子标题，则父章节的内容就是从父标题结束到第一个子标题开始的部分
                parent_content_end_pos = sub_match.start()
                parent_content = full_block_content[len(match.group(0)):parent_content_end_pos].strip()
            else:
                # 如果没有子标题，那么整个块的内容都属于这个标题
                parent_content = full_block_content

            # 只有当父章节自身有实质性内容时，才把它作为一个独立的逻辑块
            # 这里的标题是父章节的标题，内容是父章节自身的概述内容
            if parent_content and len(parent_content) > 20: # 增加长度判断，避免空行等无效内容
                sections.append({'title': block_title, 'content': parent_content, 'level': block_level})

            # 递归或循环处理子章节（为了简化，这里我们依赖后续的块处理）
            # 当前逻辑是：将父章节和其下的所有子章节作为一个整体块，然后让下一轮的拆分去处理子章节
            # 为了更精细地处理，我们将每个子章节也拆分出来
            
            # 重新在完整块中查找所有子章节
            sub_matches = list(sub_header_pattern.finditer(full_block_content))
            for j, sub_match_item in enumerate(sub_matches):
                sub_start = sub_match_item.start()
                sub_end = sub_matches[j+1].start() if j + 1 < len(sub_matches) else len(full_block_content)
                
                sub_content = full_block_content[sub_start:sub_end].strip()
                sub_title_match = re.match(r'^(?:#+)\s+(.+)$', sub_content.split('\n')[0])
                sub_title = sub_title_match.group(1).strip() if sub_title_match else "子章节"
                
                sections.append({
                    'title': sub_title,
                    'content': sub_content,
                    'level': len(sub_match_item.group(1))
                })

        return sections

    def _determine_optimal_split_level(self, content: str, default_level: int) -> int:
        """
        【新增】智能确定最佳分割层级
        """
        header_levels = []
        for line in content.split('\n'):
            match = re.match(r'^(#{1,6})\s+', line.strip())
            if match:
                header_levels.append(len(match.group(1)))
        
        if not header_levels:
            return default_level
        
        # 统计各层级的频率
        level_counts = {}
        for level in header_levels:
            level_counts[level] = level_counts.get(level, 0) + 1
        
        # 选择合适的分割层级：
        # 1. 优先选择频率较高的层级
        # 2. 不选择过深的层级（避免碎片化）
        # 3. 考虑内容的结构特点
        
        # 如果是教师通讯录类型，通常三级标题是系别
        if re.search(r'### [^#\n]+系', content):
            return 3
        
        # 否则选择最常见的层级，但不超过4级
        most_common_level = max(level_counts.items(), key=lambda x: x[1])[0]
        return min(most_common_level, 4)

    def _read_file_content(self, file_path: str) -> str:
        """
        【新增】统一的文件内容读取方法，支持txt、md、pdf等格式
        """
        file_extension = os.path.splitext(file_path)[1].lower()
        
        if file_extension == '.pdf':
            return self._read_pdf_content(file_path)
        elif file_extension in ['.txt', '.md', '.markdown']:
            return self._read_text_content(file_path)
        else:
            # 默认按文本文件处理
            self._log(f"⚠️ 未知文件类型 {file_extension}，尝试按文本文件处理", "WARNING")
            return self._read_text_content(file_path)

    def _read_text_content(self, file_path: str) -> str:
        """读取文本文件内容"""
        try:
            with open(file_path, 'r', encoding='utf-8') as f:
                return f.read()
        except UnicodeDecodeError:
            # 如果UTF-8解码失败，尝试其他编码
            try:
                with open(file_path, 'r', encoding='gbk') as f:
                    return f.read()
            except:
                with open(file_path, 'r', encoding='latin-1') as f:
                    return f.read()

    def _clean_pdf_text(self, text: str) -> str:
        """
        【【【新增辅助函数】】】
        清理从PDF提取的文本中的常见问题。
        """
        # 移除由字符映射失败产生的 (cid:...) 乱码
        text = re.sub(r'\(cid:\d+\)', '', text)
        # 移除过多的空行
        text = re.sub(r'\n\s*\n', '\n\n', text)
        # 移除行尾的连字符（通常由分页引起）
        text = re.sub(r'-\n', '', text)
        return text.strip()
    
    def _read_pdf_content(self, file_path: str) -> str:
        """
        【新增】读取PDF文件内容
        支持多种PDF解析库，按优先级尝试
        """
        content = ""
        
        # 方案1: 优先使用 pdfplumber（推荐，表格处理较好）
        try:
            import pdfplumber
            self._log(f"📖 使用 pdfplumber 解析PDF: {os.path.basename(file_path)}", "INFO")
            
            with pdfplumber.open(file_path) as pdf:
                for page_num, page in enumerate(pdf.pages, 1):
                    try:
                        page_text = page.extract_text()
                        if page_text:
                            content += f"\n\n--- 第{page_num}页 ---\n\n{page_text}"
                            
                        # 提取表格数据
                        tables = page.extract_tables()
                        for table_idx, table in enumerate(tables):
                            if table:
                                content += f"\n\n### 表格 {table_idx + 1}\n\n"
                                # 转换为Markdown表格格式
                                for row_idx, row in enumerate(table):
                                    if row:
                                        row_text = " | ".join(str(cell) if cell else "" for cell in row)
                                        content += f"| {row_text} |\n"
                                        if row_idx == 0:  # 添加表头分隔符
                                            content += "| " + " | ".join("---" for _ in row) + " |\n"
                    except Exception as e:
                        self._log(f"⚠️ 第{page_num}页解析失败: {e}", "WARNING")
                        continue
            
            if content.strip():
                return self._clean_pdf_text(content.strip())
                
        except ImportError:
            self._log("📚 pdfplumber 未安装，尝试其他PDF解析方案...", "INFO")
        except Exception as e:
            self._log(f"⚠️ pdfplumber 解析失败: {e}，尝试其他方案...", "WARNING")
        
        # 方案2: 使用 PyPDF2 
        try:
            import PyPDF2
            self._log(f"📖 使用 PyPDF2 解析PDF: {os.path.basename(file_path)}", "INFO")
            
            with open(file_path, 'rb') as file:
                reader = PyPDF2.PdfReader(file)
                for page_num, page in enumerate(reader.pages, 1):
                    try:
                        page_text = page.extract_text()
                        if page_text:
                            content += f"\n\n--- 第{page_num}页 ---\n\n{page_text}"
                    except Exception as e:
                        self._log(f"⚠️ 第{page_num}页解析失败: {e}", "WARNING")
                        continue
            
            if content.strip():
                return self._clean_pdf_text(content.strip())
                
        except ImportError:
            self._log("📚 PyPDF2 未安装，尝试其他PDF解析方案...", "INFO")
        except Exception as e:
            self._log(f"⚠️ PyPDF2 解析失败: {e}，尝试其他方案...", "WARNING")
        
        # 方案3: 使用 fitz (PyMuPDF)
        try:
            import fitz  # PyMuPDF
            self._log(f"📖 使用 PyMuPDF 解析PDF: {os.path.basename(file_path)}", "INFO")
            
            doc = fitz.open(file_path)
            for page_num in range(len(doc)):
                try:
                    page = doc.load_page(page_num)
                    page_text = page.get_text()
                    if page_text:
                        content += f"\n\n--- 第{page_num + 1}页 ---\n\n{page_text}"
                except Exception as e:
                    self._log(f"⚠️ 第{page_num + 1}页解析失败: {e}", "WARNING")
                    continue
            doc.close()
            
            if content.strip():
                return self._clean_pdf_text(content.strip())
                
        except ImportError:
            self._log("📚 PyMuPDF 未安装", "INFO")
        except Exception as e:
            self._log(f"⚠️ PyMuPDF 解析失败: {e}", "WARNING")
        
        # 如果所有方案都失败
        if not content.strip():
            raise Exception("无法解析PDF文件：所有PDF解析库都失败或未安装。请安装 pdfplumber、PyPDF2 或 PyMuPDF 中的任意一个。")
        
        return self._clean_pdf_text(content.strip())

    def _validate_file_type(self, file_path: str) -> bool:
        """验证文件类型是否支持"""
        supported_extensions = ['.txt', '.md', '.markdown', '.pdf']
        file_extension = os.path.splitext(file_path)[1].lower()
        
        if file_extension not in supported_extensions:
            self._log(f"❌ 不支持的文件类型: {file_extension}", "ERROR")
            return False
        
        return True
    def _extract_main_title_from_content(self, content: str) -> str:
        """从内容中提取主标题"""
        for line in content.split('\n'):
            line = line.strip()
            if line.startswith('#'):
                title_text = re.sub(r"^#{1,6}\s*([0-9]+(?:\.[0-9]+)*)?\s*", '', line).strip()
                if title_text:
                    return title_text
        return "文档摘要"        
    def _section_sort_key(self, section_num: str) -> tuple:
        """为章节号生成排序键，支持类似 '2.1.17' 格式的自然排序"""
        try:
            if section_num == 'unknown':
                return (999, 999, 999)
            parts = section_num.split('.')
            return tuple(int(part) for part in parts) + (0,) * (3 - len(parts))
        except (ValueError, AttributeError):
            return (999, 999, 999)

    def find_section_by_path(self, structure: List[Dict], path_titles: List[str]) -> Optional[Dict]:
            """
            【V2 - 鲁棒匹配版】根据标题路径列表在文档结构中查找对应的章节。
            - 核心修改: 在比较路径前，对双方都进行标准化处理，忽略格式差异。
            """
            if not path_titles:
                return None

            # 1. 对要查找的目标路径进行标准化
            target_path_str = " -> ".join(path_titles)
            normalized_target_path = self.service.normalize_title(target_path_str)

            for section in structure:
                # 2. 对文档中每个章节的路径也进行标准化
                current_path = section.get('full_path', '')
                normalized_current_path = self.service.normalize_title(current_path)

                # 3. 比较两个标准化后的路径
                if normalized_current_path == normalized_target_path:
                    self._log(f"  - 🎯 [路径定位] 成功找到路径 '{target_path_str}' 对应的章节: {section.get('number')}", "DEBUG")
                    return section

            self._log(f"  - ℹ️ [路径定位] 未找到与 '{target_path_str}' 完全匹配的单一章节（此为预检查，属正常情况）。", "DEBUG")
            return None
    def _preprocess_md_json_content(self, content: str, source: str) -> str:
        """
        【新位置】预处理器，用于检测和转换内嵌在Markdown中的JSON数据。
        """
        json_match = re.search(r'```(?:json)?\s*(\[[\s\S]*\])\s*```', content, re.DOTALL)
        
        if not json_match:
            return content

        json_string = json_match.group(1).strip()
        
        try:
            data = json.loads(json_string)
            if not isinstance(data, list):
                self._log(f"  - ⚠️ 检测到JSON块，但其内容不是列表格式，跳过预处理。", "WARNING")
                return content
        except json.JSONDecodeError:
            self._log(f"  - ⚠️ 检测到JSON代码块，但解析失败，跳过预处理。", "WARNING")
            return content

        new_md_lines = []
        for item in data:
            if isinstance(item, dict):
                question = item.get("question")
                answer = item.get("answer")
                
                if question and answer:
                    new_md_lines.append(f"### {question}\n")
                    new_md_lines.append(f"{answer}\n\n")

        if new_md_lines:
            self._log(f"  - ✨ 检测到来自 '{source}' 的内嵌JSON，已自动转换为 {len(new_md_lines)} 个标准Markdown章节。", "SUCCESS")
            return "".join(new_md_lines)
        else:
            self._log(f"  - ⚠️ JSON块中未找到有效的 'question'/'answer' 对，跳过预处理。", "WARNING")
            return content   