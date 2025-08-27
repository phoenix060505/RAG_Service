# core/markdown/service.py

import os
from typing import List, Dict, Any, Optional, Tuple
from .parser import MarkdownParser
from .normalizer import MarkdownNormalizer
from .modifier import MarkdownModifier
from .chunker import MarkdownChunker


class MarkdownService:
    """
    作为所有Markdown相关操作的协调器。
    它组合了解析器、格式化器、修改器和分块器的功能，
    为上层应用逻辑(IntelligentIntegrator)提供一个清晰、高层的API接口。
    """

    def __init__(self, integrator: any):
        """
        初始化MarkdownService及其所有子组件，并完成依赖注入。
        """
        self.integrator = integrator
        self._log = integrator._log
        self.config = integrator.config
        
        # 1. 创建子服务实例
        self.parser = MarkdownParser(integrator)
        self.normalizer = MarkdownNormalizer(integrator)
        self.chunker = MarkdownChunker(integrator)
        
        # 【关键修复】设置 chunker 需要的路径
        self.chunker.master_doc_path = integrator.master_doc_path
        
        # 2. 创建 modifier 并注入依赖
        self.modifier = MarkdownModifier(integrator,
                                        parser=self.parser,
                                        normalizer=self.normalizer,
                                        chunker=self.chunker)

        # 3. 注入 service 引用
        self.parser.set_service(self)
        self.normalizer.set_service(self)
        self.chunker.set_service(self)
        self.modifier.set_service(self)

    def read_and_parse_document(self, file_path: str) -> Tuple[List[str], List[Dict]]:
        """读取文件内容，并返回行列表和文档结构。"""
        content = self.parser._read_file_content(file_path)
        lines = content.splitlines(True)  # 保留换行符
        structure = self.parser._get_document_structure(lines)
        return lines, structure

    def apply_creation_plan(self, lines: List[str], plan: Dict, title: str, content: str, source: str) -> Tuple[List[str], Optional[Dict], bool]:
        """应用一个创建新章节的计划。"""
        updated_lines, metadata, _, _, applied = self.modifier._apply_plan_to_lines(lines, plan, title, content, source)
        return updated_lines, metadata, applied

    def apply_update_plan(self, lines: List[str], section_number: str, new_content: str, source: str, new_title: Optional[str] = None) -> Tuple[List[str], bool]:
        """应用一个更新已有章节的计划。"""
        return self.modifier._replace_section_content(section_number, new_content, source, lines, new_title)

    def rename_section(self, lines: List[str], section_number: str, new_title: str) -> Tuple[List[str], bool]:
        """重命名一个章节。"""
        return self.modifier._rename_section_in_lines(lines, section_number, new_title)

    def renumber_all_sections(self, lines: List[str]) -> Tuple[List[str], Dict[str, str]]:
        """为所有章节重新编号，并返回编号变更的映射。"""
        return self.modifier._renumber_sections(lines)

    def final_cleanup_and_save(self, lines: List[str], file_path: str):
        """对文档进行最后清理并保存到文件。"""
        cleaned_lines = self.normalizer._clean_unnecessary_placeholders(lines)
        with open(file_path, 'w', encoding='utf-8') as f:
            f.writelines(cleaned_lines)
        self._log(f"✅ 文档已成功清理并保存到 {file_path}", "SUCCESS")

    def update_section_metadata_in_vector_db(self, section_number: str, new_title: str):
        """在向量数据库中更新章节的元数据。"""
        self.integrator.update_section_metadata_in_vector_db(section_number, new_title)

    def generate_and_save_outline(self):
        """生成并保存文档大纲。"""
        self.parser._generate_and_save_outline()

    def get_document_structure(self, lines: List[str]) -> List[Dict]:
        return self.parser._get_document_structure(lines)
    def validate_file_type(self, file_path: str) -> bool:
        """验证文件类型是否支持"""
        return self.parser._validate_file_type(file_path)
    
    def read_file_content(self, file_path: str) -> str:
        """读取文件内容"""
        return self.parser._read_file_content(file_path)
    
    def is_content_meaningful(self, content: str) -> bool:
        """判断内容是否有意义"""
        return self.modifier._is_content_meaningful(content)
    
    def split_by_headers(self, content: str, split_level: int = 2) -> List[Dict]:
        """基于标题分割文档"""
        return self.parser._split_document_by_headers(content, split_level)
    
    def has_direct_children(self, section: Dict, doc_structure: List[Dict]) -> bool:
        """检查章节是否有直接子章节"""
        return self.parser._has_direct_children(section, doc_structure)
    
    def extract_all_chunks(self) -> List[Dict]:
        """提取所有数据块"""
        return self.chunker.extract_chunks_from_doc()
    
    def sync_section_to_vector_db(self, section_number: str):
        """同步单个章节到向量数据库"""
        self.integrator.sync_section_in_vector_database(section_number)
    
    def delete_sections_from_vector_db(self, section_numbers: List[str]):
        """从向量数据库中删除章节"""
        self.integrator.delete_sections_from_vector_db(section_numbers)

    def get_block_indices(self, structure: List[Dict], section_number: str) -> Tuple[int, int]:
        """获取指定章节在文档中的起止行索引"""
        return self.parser._get_block_indices(structure, section_number)

    def get_section_own_content_indices(self, lines: List[str], structure: List[Dict], section_index: int) -> Tuple[int, int]:
        """获取章节自身内容的边界索引"""
        return self.parser._get_section_own_content_indices(lines, structure, section_index)

    def find_insertion_point(self, lines: List[str], structure: List[Dict], parent_number: str, new_level: int) -> int:
        """查找插入新章节的位置"""
        return self.parser._find_insertion_point(lines, structure, parent_number, new_level)

    def get_document_outline(self, lines: List[str]) -> str:
        """生成包含所有【带编号】标题的完整目录。"""
        return self.parser._get_document_outline(lines)

    def clean_markdown_content(self, text: str) -> str:
        """一个通用的Markdown清理函数，移除格式化标记。"""
        return self.chunker._clean_markdown_content(text)

    def normalize_title(self, title: str) -> str:
        """标准化标题，用于鲁棒比较。"""
        return self.normalizer._normalize_title(title)

    def strip_markdown_headers(self, text: str) -> str:
        """移除Markdown标题行。"""
        return self.normalizer.strip_markdown_headers(text)    
    def extract_main_title(self, content: str) -> str:
        """从内容中提取主标题。"""
        return self.parser._extract_main_title_from_content(content)

    def semantic_chunking(self, content: str) -> str:
        """对内容进行语义分块。"""
        return self.chunker._semantic_preprocessing_and_chunking(content)
    def is_valid_section_title(self, title: str) -> bool:
        """判断标题是否有效。"""
        return self.modifier.is_valid_section_title(title)    
    def find_section_by_path(self, structure: List[Dict], path_titles: List[str]) -> Optional[Dict]:
        """根据标题路径列表查找章节。"""
        return self.parser.find_section_by_path(structure, path_titles)    
    def extract_chunks_for_section(self, section: Dict, structure: List[Dict], lines: List[str]) -> List[Dict]:
        """为单个章节生成用于向量化的块列表。"""
        return self.chunker._extract_chunks_for_single_section(section, structure, lines)    
    def get_next_available_number(self, structure: List[Dict], parent_number: str, level: int) -> str:
        """获取下一个可用的章节编号。"""
        return self.modifier._get_next_available_number(structure, parent_number, level)

    def create_clean_section_block(self, header_hashes: str, number: str, title: str, content: Optional[str]) -> List[str]:
        """创建格式清洁的章节块。"""
        return self.modifier._create_clean_section_block(header_hashes, number, title, content)
    def section_sort_key(self, section_num: str) -> tuple:
            """为章节号生成排序键。"""
            return self.parser._section_sort_key(section_num)
    def cleanup_placeholders(self, lines: List[str]) -> List[str]:
            """对最终的行列表进行后处理，清理不必要的占位符。"""
            # 这个调用会指向我们已经移动到 normalizer.py 中的函数
            return self.normalizer._clean_unnecessary_placeholders(lines)    
    def preprocess_content(self, content: str, source: str) -> str:
        """提供一个公共接口来预处理输入内容（例如，转换内嵌的JSON）。"""
        return self.parser._preprocess_md_json_content(content, source)    