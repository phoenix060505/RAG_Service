import time
from typing import List, Dict, Any, Optional
import hashlib
import traceback
import re
class VectorDBHandlerMixin:
    def sync_vector_database(self) -> List[Dict]:
        """
        【修复】智能同步向量数据库：清空所有数据，然后从当前MD文件重新构建
        """
        try:
            self._log("🔄 开始智能同步向量数据库...", "INFO")
            
            # 1. 从当前MD文件提取所有块
            current_chunks = self.md_service.extract_all_chunks()
            if not current_chunks:
                self._log("⚠️ 未能从文档中提取任何块，将清空向量库。", "WARNING")
            
            # 2. 清空整个向量库
            self._log("🗑️ 清空向量库中的所有数据...", "INFO")
            self.chroma_client.clear_collection()
            
            # 3. 重新添加当前文档的所有数据
            if current_chunks:
                self._log(f"🔌 重新添加当前文档的 {len(current_chunks)} 个知识块...", "INFO")
                # 增加一个短暂的延时，确保数据库清空操作完全生效
                time.sleep(1) 
                self.chroma_client.batch_add_or_update_chunks(current_chunks)
                # 增加延时，确保数据写入完成再继续
                time.sleep(2) 
            else:
                self._log("📝 当前文档为空模板，向量库已清空。", "INFO")
            
            self._log("✅ 智能同步完成", "SUCCESS")
            self.md_service.generate_and_save_outline()

            # 【关键修复】直接返回刚刚处理过的块的信息，而不是重新查询可能受限的数据库。
            # 这样可以避免因 get_processed_documents() 的默认限制导致数量显示错误。
            processed_chunks_info = []
            for chunk in current_chunks:
                metadata = chunk.get('metadata', {})
                processed_chunks_info.append({
                    'id': chunk.get('id', 'unknown'),
                    'title': metadata.get('title', '未知'),
                    'section_number': metadata.get('section_number', ''),
                    'source': metadata.get('source', ''),
                    'last_updated': metadata.get('last_updated', ''),
                })
            
            # 保持与原函数一致的排序逻辑
            def natural_sort_key(item):
                try: return tuple(map(int, item['section_number'].split('.')))
                except: return (float('inf'),)
            processed_chunks_info.sort(key=natural_sort_key)
            
            return processed_chunks_info
            
        except Exception as e:
            self._log(f"❌ 向量数据库同步失败: {e}", "ERROR")
            return [] # 失败则返回空列表
    def _batch_update_vector_db(self, section_numbers: List[str], current_lines: List[str]):
        """
        【新增】根据延迟更新策略，批量更新向量数据库。
        先统一删除，再统一添加。
        """
        if not section_numbers:
            self._log("  - ℹ️ 无需批量更新向量库，跳过。", "INFO")
            return

        # 使用 set 去重
        unique_section_numbers = list(set(section_numbers))
        self._log(f"🔄 开始批量同步向量库，涉及 {len(unique_section_numbers)} 个章节...", "INFO")

        # 1. 批量删除所有受影响章节的旧向量
        try:
            self._log(f"    - ♻️ 准备批量删除章节: {unique_section_numbers}", "DEBUG")
            # 直接访问 collection 对象来执行批量删除
            self.chroma_client.collection.delete(where={"section_number": {"$in": unique_section_numbers}})
            self._log("    - ✅ 批量删除成功。", "SUCCESS")
        except Exception as e:
            self._log(f"    - ❌ 批量删除向量时失败: {e}，为保证数据一致性，中止本次同步。", "ERROR")
            return # 关键：删除失败则不进行后续添加，避免数据冗余

        # 短暂等待，确保数据库删除操作生效
        time.sleep(0.5)

        # 2. 从更新后的文档内容中，为这些章节批量生成新向量块
        all_new_chunks = []
        structure = self._get_document_structure(current_lines)
        self._log("    - 🧠 准备为更新后的章节批量生成新向量...", "DEBUG")
        for section_number in unique_section_numbers:
            # 使用 _extract_chunks_for_single_section 为每个章节提取块
            section_data = next((s for s in structure if s.get('number') == section_number), None)
            if section_data:
                chunks_for_section = self._extract_chunks_for_single_section(section_data, structure, current_lines)
                all_new_chunks.extend(chunks_for_section)
            else:
                self._log(f"    - ⚠️ 在生成新向量时未找到章节 {section_number}，可能已被删除或重命名。", "WARNING")

        # 3. 批量添加所有新生成的向量块
        if all_new_chunks:
            self._log(f"    - 🔌 准备批量添加 {len(all_new_chunks)} 个新向量块...", "DEBUG")
            try:
                self.chroma_client.batch_add_or_update_chunks(all_new_chunks)
                self._log("    - ✅ 批量添加成功。", "SUCCESS")
            except Exception as e:
                self._log(f"    - ❌ 批量添加向量时失败: {e}", "ERROR")
        else:
            self._log("    - ℹ️ 没有需要添加的新向量块。", "INFO")
        
        self._log("✅ 向量库批量同步完成。", "SUCCESS")

    def _delete_vector_db_for_section(self, section_number: str):
        """
        【已修复】删除与指定章节编号关联的所有向量块。
        - 错误原因：之前错误地调用了 self.chroma_client.delete()，该方法不存在。
        - 修复方案：直接访问 self.chroma_client 内部的 self.collection 对象，并调用其原生的 delete 方法。
        """
        self._log(f"    - ♻️ 正在删除章节 {section_number} 的旧向量...", "DEBUG")
        try:
            # 【关键修复】直接访问封装类内部的 collection 对象来执行操作
            self.chroma_client.collection.delete(where={"section_number": section_number})
            self._log(f"    - ✅ 成功删除章节 {section_number} 的旧向量。", "SUCCESS")
        except Exception as e:
            self._log(f"    - ❌ 删除章节 {section_number} 的旧向量失败: {e}", "ERROR")


    def _chunk_and_embed_section(self, section_number: str, current_lines: List[str]):
        """
        【修改後】为单个章节分块并将其嵌入向量数据库。
        - 在找不到章节时抛出异常。
        """
        self._log(f"    - 🧠 正在为章节 {section_number} 生成新向量...", "DEBUG")

        structure = self._get_document_structure(current_lines) # 或者 self.md_service.get_document_structure
        section_data = next((s for s in structure if s.get('number') == section_number), None)

        if not section_data:
            error_msg = f"未找到章节 {section_number} 用于嵌入。"
            self._log(f"    - ❌ {error_msg}", "ERROR")
            raise ValueError(error_msg)

        chunks_to_add = self.md_service.extract_chunks_for_section(section_data, structure, current_lines)

        if chunks_to_add:
            self.chroma_client.batch_add_or_update_chunks(chunks_to_add)
            self._log(f"    - ✅ 成功嵌入章节 {section_number} 的 {len(chunks_to_add)} 个新向量块。", "SUCCESS")
    def delete_sections_from_vector_db(self, section_numbers: List[str]):
            """
            【新增】公共接口，用于从向量数据库中批量删除指定章节的所有知识块。
            """
            if not section_numbers:
                self._log("  - ℹ️ 批量删除：章节列表为空，跳过。", "INFO")
                return
            
            self._log(f"  - ♻️ 请求通过 MarkdownService 批量删除 {len(section_numbers)} 个章节的向量...", "DEBUG")
            # 将调用委托给 md_service，md_service 再调用 chunker
            self.md_service.delete_sections_from_vector_db(section_numbers) 
# 文件: core/vector_db_handler.py
# 将以下三个新函数添加到 VectorDBHandlerMixin 类中

    def sync_section_in_vector_database(self, section_number: str):
        """
        【新位置】增量同步：只更新指定章节在向量数据库中的内容。
        """
        self._log(f"🔄 开始对章节 {section_number} 执行增量同步...", "INFO")
        try:
            # 1. 删除旧块
            self._log(f"  - 步骤1: 正在删除章节 {section_number} 的旧知识块...", "DEBUG")
            existing_chunks = self.chroma_client.collection.get(where={"section_number": section_number})
            
            if existing_chunks and existing_chunks['ids']:
                self.chroma_client.collection.delete(ids=existing_chunks['ids'])
                self._log(f"  - ✅ 成功删除 {len(existing_chunks['ids'])} 个旧知识块。", "SUCCESS")
            else:
                self._log(f"  - ℹ️ 数据库中未找到章节 {section_number} 的旧知识块，无需删除。", "INFO")

            # 2. 从主文档提取新块 (通过md_service)
            self._log(f"  - 步骤2: 正在从主文档中提取章节 {section_number} 的新内容...", "DEBUG")
            all_chunks = self.md_service.extract_all_chunks()
            new_chunks_for_section = [
                chunk for chunk in all_chunks if chunk.get("metadata", {}).get("section_number") == section_number
            ]

            if not new_chunks_for_section:
                self._log(f"  - ℹ️ 章节 {section_number} 内容为空或无需索引，未生成新块。同步完成。", "INFO")
                return
                
            self._log(f"  - ✅ 成功为章节 {section_number} 生成 {len(new_chunks_for_section)} 个新知识块。", "SUCCESS")
            
            # 3. 添加新块
            self._log(f"  - 步骤3: 正在将 {len(new_chunks_for_section)} 个新知识块添加回数据库...", "DEBUG")
            ids_to_add = [chunk['id'] for chunk in new_chunks_for_section]
            documents_to_add = [chunk['content'] for chunk in new_chunks_for_section]
            metadatas_to_add = [chunk['metadata'] for chunk in new_chunks_for_section]
            
            self.chroma_client.collection.add(
                ids=ids_to_add,
                documents=documents_to_add,
                metadatas=metadatas_to_add
            )
            
            self._log(f"✅ 章节 {section_number} 增量同步成功！", "SUCCESS")

        except Exception as e:
            self._log(f"❌ 章节 {section_number} 增量同步失败: {e}\n{traceback.format_exc()}", "ERROR")

    def update_section_metadata_in_vector_db(self, section_number: str, new_title: str):
        """
        【新位置】增量同步：只更新指定章节在向量数据库中的元数据（如标题）。
        """
        self._log(f"🔄 开始对章节 {section_number} 执行元数据增量同步 (新标题: '{new_title}')...", "INFO")
        try:
            # 1. 获取现有块
            self._log(f"  - 步骤1: 正在获取章节 {section_number} 的所有知识块...", "DEBUG")
            existing_chunks = self.chroma_client.collection.get(
                where={"section_number": section_number},
                include=["metadatas", "documents"]
            )

            if not existing_chunks or not existing_chunks['ids']:
                self._log(f"  - ℹ️ 数据库中未找到章节 {section_number} 的知识块，无需更新。", "INFO")
                return

            ids_to_update = existing_chunks['ids']
            metadatas_to_update = existing_chunks['metadatas']
            documents_to_update = existing_chunks['documents']
            
            self._log(f"  - 步骤2: 正在更新 {len(ids_to_update)} 个知识块的元数据...", "DEBUG")

            # 2. 遍历并修改元数据
            for metadata in metadatas_to_update:
                old_title = metadata.get('title', '')
                suffix_match = re.search(r'(\s*\(部分\s*\d+/\d+\))$', old_title)
                
                if suffix_match:
                    suffix = suffix_match.group(1)
                    updated_title = f"{new_title}{suffix}"
                else:
                    updated_title = new_title
                
                metadata['title'] = updated_title

                old_path = metadata.get('full_path', '')
                if ' -> ' in old_path:
                    path_parts = old_path.split(' -> ')
                    path_parts[-1] = new_title
                    metadata['full_path'] = ' -> '.join(path_parts)
                else:
                    metadata['full_path'] = new_title

            # 3. 使用 upsert 更新
            self.chroma_client.collection.upsert(
                ids=ids_to_update,
                metadatas=metadatas_to_update,
                documents=documents_to_update
            )
            
            self._log(f"✅ 章节 {section_number} 元数据增量同步成功！", "SUCCESS")

        except Exception as e:
            self._log(f"❌ 章节 {section_number} 元数据增量同步失败: {e}\n{traceback.format_exc()}", "ERROR")

    def delete_sections_from_vector_db(self, section_numbers: List[str]):
        """
        【新位置】根据一个章节号列表，从向量数据库中删除所有相关的知识块。
        """
        if not section_numbers:
            self._log("  - ℹ️ 无需删除的章节号，跳过数据库操作。", "INFO")
            return

        self._log(f"🔄 开始从数据库批量删除 {len(section_numbers)} 个章节及其相关知识块...", "INFO")
        try:
            self.chroma_client.collection.delete(
                where={"section_number": {"$in": section_numbers}}
            )
            self._log(f"✅ 批量删除增量同步成功！", "SUCCESS")

        except Exception as e:
            self._log(f"❌ 批量删除增量同步失败: {e}\n{traceback.format_exc()}", "ERROR")                       