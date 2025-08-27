import re
from typing import List
from thefuzz import fuzz
from typing import Optional
from .parser import MarkdownParser
class MarkdownNormalizer:
    def __init__(self, integrator):
        """
        MarkdownNormalizer 服务的构造函数。
        通过传入主 integrator 实例来获取所有需要的依赖（如配置、日志、LLM服务等）。
        """
        self.integrator = integrator
        self._log = self.integrator._log
        self.config = self.integrator.config
        self.llm_service = self.integrator.llm_service
        self.TOP_LEVEL_SECTIONS = self.integrator.TOP_LEVEL_SECTIONS
        self.prompts = self.integrator.prompts
        self.service = None 
        self.parser = MarkdownParser(integrator)

    def set_service(self, service): 
        """接收并保存对顶层 service 的引用"""
        self.service = service    

    def _normalize_markdown_content(self, content: str, target_level: int, target_title: str = "") -> str:

        if not content or not content.strip():
            return "> 待补充..."

        processed_content = self._remove_duplicate_titles(content, target_title)

        processed_content = self._normalize_special_formats(processed_content)
        
        lines = processed_content.strip().split('\n')
        
        original_levels = []
        for line in lines:
            match = re.match(r"^\s*(#+)\s+", line)
            if match:
                original_levels.append(len(match.group(1)))
        
        if not original_levels:
            final_content = '\n'.join(lines).strip()
            return self._clean_extra_blank_lines(final_content) if final_content else "> 待补充..."

        min_original_level = min(original_levels)
        level_offset = (target_level + 1) - min_original_level

        processed_lines = []
        for line in lines:
            match = re.match(r"^\s*(#+)\s+(.*)", line)
            if match:
                current_level = len(match.group(1))
                title_text = match.group(2).strip()
                
                new_level = min(max(current_level + level_offset, 1), 6)
                
                processed_lines.append(f"{'#' * new_level} {title_text}")
            else:
                processed_lines.append(line)

        result = '\n'.join(processed_lines).strip()
        
        result = self._clean_extra_blank_lines(result)

        return result if result else "> 待补充..."

    def _normalize_special_formats(self, content: str) -> str:
        """标准化特殊格式，如VuePress的tip框"""
        content = re.sub(
            r'::: tip (.*?)\n(.*?)\n:::',
            r'> **\1**\n>\n> \2',
            content,
            flags=re.DOTALL
        )
        
        return content

    def _remove_duplicate_titles(self, content: str, target_title: str) -> str:
        """移除与目标章节重复的标题"""
        lines = content.split('\n')
        filtered_lines = []
        
        normalized_target = self._normalize_title(target_title)
        
        for line in lines:
            line_stripped = line.strip()
            
            if line_stripped.startswith('#'):
                title_content = re.sub(r'^#{1,6}\s*', '', line_stripped).strip()
                title_content = re.sub(r'^[0-9]+(?:\.[0-9]+)*\s*', '', title_content).strip()
                
                normalized_line_title = self._normalize_title(title_content)
                
                if self._titles_are_similar(normalized_line_title, normalized_target):
                    self._log(f"    - 移除重复标题: {line_stripped}", "DEBUG")
                    continue
            
            filtered_lines.append(line)

        return '\n'.join(filtered_lines)    

    def _titles_are_similar(self, title1: str, title2: str, threshold: int = 85) -> bool:
        """
        【修改版】使用 thefuzz 判断两个标题是否相似。
        - 相比原始的词汇重叠算法，此方法更鲁棒。
        - 利用了类中已有的 _normalize_title 方法进行预处理，整合度更高。
        """
        if not title1 or not title2:
            return False
        
        normalized1 = self._normalize_title(title1)
        normalized2 = self._normalize_title(title2)
        
        similarity = fuzz.ratio(normalized1, normalized2)
        
        return similarity >= threshold    

    def _clean_extra_blank_lines(self, content: str) -> str:
        """
        【新增】清理多余的空行，最多只保留一个连续的空行（即两个换行符）。
        """
        if not content:
            return ""
        return re.sub(r'\n{3,}', '\n\n', content)

    def strip_markdown_headers(self, text: str) -> str:
        """移除Markdown标题"""
        if not isinstance(text, str):
            return ""
        return re.sub(r'^#{1,6}\s+.*?\n', '', text, flags=re.MULTILINE)

    def _normalize_title(self, title: str) -> str:
        """
        【V2 - 强化版】标准化标题，用于不区分大小写、空格和标点的鲁棒比较。
        - 核心修改: 增加了移除所有标点符号的逻辑，使得 "黄页（电话、邮箱、联系方式）" 和 "黄页电话邮箱联系方式" 
                      在标准化后能够完全相等，从而修复了顶级章节精确匹配失败的Bug。
        """
        if not title:
            return ""
            
        title = re.sub(r'^[0-9]+(?:\.[0-9]+)*\s*', '', title)
        

        title = re.sub(r'[^\w\s\u4e00-\u9fff]', '', title)
        
        title = title.lower()
        title = re.sub(r'\s+', '', title).strip() 
        return title    

    def _sanitize_title_path(self, path: List[str]) -> List[str]:
            sanitized_path = []
            if not isinstance(path, list):
                return []
                
            for title in path:
                if not isinstance(title, str): continue
                
                clean_title = re.sub(r"^\d+(\.\d+)*\s+", "", title).strip()

                clean_title = re.sub(r"[^\w\s\u4e00-\u9fa5\-_()]", "", clean_title).strip()
                
                if clean_title:
                    sanitized_path.append(clean_title)
            return sanitized_path

    def _clean_non_standard_markdown(self, content: str) -> str:
        """
        一个后处理器，用于捕获并转换LLM可能仍然返回的非标准Markdown。
        """
        content = re.sub(r':::\s*tip\s*\n(.*?)\n:::', r'> **提示**：\n> \1', content, flags=re.DOTALL)
        content = re.sub(r':::\s*warning\s*\n(.*?)\n:::', r'> **警告**：\n> \1', content, flags=re.DOTALL)
        content = re.sub(r':::\s*danger\s*\n(.*?)\n:::', r'> **危险**：\n> \1', content, flags=re.DOTALL)
        content = re.sub(r'<Badge.*?>', '', content)
        content = re.sub(r'^\s*#+\s*$', '', content, flags=re.MULTILINE)

        return content
    def _clean_unnecessary_placeholders(self, lines: List[str]) -> List[str]:
        """
        后处理：清理不必要的占位符
        """
        cleaned_lines = []
        structure = self.parser._get_document_structure(lines)
        
        i = 0
        while i < len(lines):
            line = lines[i]
            
            # 检测占位符行
            if line.strip() == "> 待补充...":
                # 查找这个占位符属于哪个章节
                # 向上查找最近的标题
                for j in range(i-1, -1, -1):
                    if re.match(r'^#{1,6}\s+\d+', lines[j]):
                        # 提取章节编号
                        match = re.match(r'^#{1,6}\s+(\d+(?:\.\d+)*)', lines[j])
                        if match:
                            section_number = match.group(1)
                            # 检查这个章节是否有子章节
                            has_children = any(
                                s.get('number', '').startswith(section_number + '.') 
                                for s in structure
                            )
                            if has_children:
                                # 父节点，跳过占位符
                                i += 1
                                continue
                        break
            
            cleaned_lines.append(line)
            i += 1
        
        return cleaned_lines        