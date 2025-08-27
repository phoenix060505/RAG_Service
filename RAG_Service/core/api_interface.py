import os
import re
from typing import List, Dict, Any, Text, Tuple 
import json
import traceback
from typing import Optional
import time
import threading
class APIInterfaceMixin:
    def import_document(self, file_path: str, filename: str = None, auto_sync: bool = True) -> bool:
        try:
            file_size = os.path.getsize(file_path)
            # 如果调用者没有提供别名(filename)，则默认使用完整的 file_path 作为来源标识。
            # 这样，完整的路径信息就能被传递到 update_knowledge_base 函数中。
            source = filename or file_path
            
            LARGE_FILE_THRESHOLD = 10 * 1024

            if file_size > LARGE_FILE_THRESHOLD:
                self._log(f"📊 检测到大文件 ({file_size/1024:.1f}KB)，启用智能分块处理...", "INFO")
                # 注意：这里的 source 已经是完整路径了
                return self._import_large_document_with_chunks(file_path, source, auto_sync)
            else:
                self._log(f"📄 常规文件大小 ({file_size/1024:.1f}KB)，使用标准处理...", "INFO")
                return self._import_standard_document(file_path, source, auto_sync)
                
        except Exception as e:
            self._log(f"导入文档失败: {e}", "ERROR")
            return False

    def _import_standard_document(self, file_path: str, source: str, auto_sync: bool = True) -> bool:
        try:
            with open(file_path, 'r', encoding='utf-8') as f:
                content = f.read()
            
            # 【修复】update_knowledge_base 实际返回3个值：(changes, description, context)
            changes, description, context = self.update_knowledge_base(content, source)
            
            if changes > 0:
                self._log(f"📄 文档 '{source}' 导入与实时同步成功，共计 {changes} 处变更。", "SUCCESS")
            else:
                self._log(f"📄 文档 '{source}' 导入完成，但未在主手册中产生变更。", "INFO")

            # 如果启用auto_sync且有变更，可以执行额外的同步操作
            if auto_sync and changes > 0:
                self._log("📄 执行标准文档的额外同步操作...", "DEBUG")

            return True
        except Exception as e:
            self._log(f"标准文档 '{source}' 导入失败: {e}", "ERROR")
            return False

    def _import_large_document_with_chunks(self, file_path: str, source: str, auto_sync: bool = True) -> bool:
        """
        大文件分块导入处理 - V4 (修复返回值版)
        - 修复：匹配 update_knowledge_base 的实际返回值数量
        """
        try:
            with open(file_path, 'r', encoding='utf-8') as f:
                content = f.read()
            
            chunks = self._smart_split_content(content, chunk_size=3000, overlap=200)
            self._log(f"📊 文件 '{source}' 已分为 {len(chunks)} 个块，开始逐块处理...", "INFO")
            
            success_count = 0
            total_changes = 0
            
            processing_context = {}
            commit_messages_for_summary = []
            
            for i, chunk in enumerate(chunks, 1):
                chunk_source = f"{source} (块 {i}/{len(chunks)})"
                self._log(f"📦 处理第 {i}/{len(chunks)} 块...", "INFO")
                
                try:
                    # 【修复】update_knowledge_base 实际返回3个值：(changes, description, context)
                    change_count, description, new_context = self.update_knowledge_base(
                        chunk, 
                        source=chunk_source, 
                        context=processing_context
                    )
                    
                    if change_count > 0:
                        success_count += 1
                        total_changes += change_count
                        self._log(f"✅ 第 {i} 块处理成功: {description}", "SUCCESS")
                        
                        if description:
                            commit_messages_for_summary.append(description)

                        if new_context:
                            processing_context.update(new_context)
                            if commit_messages_for_summary:
                                summary = "；".join(commit_messages_for_summary)
                                processing_context['last_chunk_summary'] = f"前面的文件块已成功执行以下操作：{summary}。"
                                self._log(f"  - 🔗 上下文摘要已更新: {summary}", "DEBUG")
                    else:
                        self._log(f"⚠️ 第 {i} 块无变更", "WARNING")

                except Exception as e:
                    self._log(f"❌ 第 {i} 块处理失败: {e}", "ERROR")
            
            # 如果启用auto_sync且有变更，可以执行额外的同步操作
            if auto_sync and total_changes > 0:
                self._log("📊 执行大文件的额外同步操作...", "DEBUG")

            if total_changes > 0:
                self._log(f"📊 大文件 '{source}' 分块处理与实时同步完成！成功处理 {success_count}/{len(chunks)} 个块，共计 {total_changes} 次变更", "SUCCESS")
            else:
                self._log(f"📊 大文件 '{source}' 分块处理完成，但未在主手册中产生变更。", "INFO")

            return total_changes > 0
            
        except Exception as e:
            self._log(f"大文件 '{source}' 分块导入失败: {e}", "ERROR")
            return False

    def _smart_split_content(self, content: str, chunk_size: int = 3000, overlap: int = 200) -> List[str]:
        """智能分块：尽量按章节边界分割，保持结构完整"""
        chunks = []
        
        # 首先检测文档是否已有结构
        lines = content.split('\n')
        headers = [line for line in lines if re.match(r'^#+\s+', line)]
        
        if len(headers) >= 3:  # 如果有3个以上标题，认为文档已有结构
            # 按章节分割（包含##和###级别的标题）
            sections = re.split(r'\n(?=#{2,3}\s)', content)
            
            current_chunk = ""
            current_section_title = ""
            
            for i, section in enumerate(sections):
                section = section.strip()
                if not section:
                    continue
                    
                # 提取章节标题
                title_match = re.match(r'^#{2,3}\s+(.+)', section.split('\n')[0])
                if title_match:
                    current_section_title = title_match.group(1)
                
                # 如果加上这个章节后会超过大小限制
                if len(current_chunk) + len(section) > chunk_size and current_chunk:
                    # 保存当前块
                    chunks.append(current_chunk.strip())
                    
                    # 开始新块，包含少量重叠内容
                    overlap_content = ""
                    if current_section_title:
                        overlap_content = f"### {current_section_title}（续）\n"
                    
                    current_chunk = overlap_content + section
                else:
                    current_chunk += "\n\n" + section if current_chunk else section
            
            # 添加最后一个块
            if current_chunk.strip():
                chunks.append(current_chunk.strip())
                
        else:
            # 没有明显结构，使用固定大小分割
            start = 0
            while start < len(content):
                end = start + chunk_size
                if end < len(content):
                    # 尝试在句子边界分割
                    while end > start + chunk_size - 100 and content[end] not in '.。\n':
                        end -= 1
                
                chunk = content[start:end]
                if start > 0:  # 添加重叠
                    overlap_start = max(0, start - overlap)
                    chunk = content[overlap_start:start] + chunk
                
                chunks.append(chunk.strip())
                start = end
        
        return [chunk for chunk in chunks if chunk.strip()]

    def import_documents_batch(self, file_paths: List[str]) -> Dict:
        """
        【V4 - 智能暂停修复版】批量处理文档，只在多文件批处理时暂停90秒。
        - 核心修复: 单文件处理时不再执行无意义的90秒暂停，避免系统假死。
        - 优化: 使用 update_knowledge_base 作为核心处理函数，并根据其返回值判断成功与否。
        """
        results = {"success": 0, "failed": 0, "details": []}
        total_files = len(file_paths)
        self._log(f"📦 开始批量处理 {total_files} 个文件...", "INFO")

        for i, file_path in enumerate(file_paths):
            # 等待暂停/继续信号
            self.pause_event.wait()
            # 检查是否需要中止任务
            if self.abort_event.is_set():
                self._log("🛑 批量处理已中止。", "WARNING")
                break

            filename = os.path.basename(file_path)
            self._log(f"--- ({i+1}/{total_files}) 开始处理: {filename} ---", "INFO")

            # 更新UI进度条
            if self.progress_callback:
                self.progress_callback(i + 1, total_files)

            try:
                # 调用核心处理流程，source参数使用简短的文件名以获得更好的日志体验
                changes, message, _ = self.update_knowledge_base(new_doc_content=file_path, source=filename)
                
                # 根据处理结果更新统计
                if "失败" not in message and "错误" not in message:
                    results["success"] += 1
                    results["details"].append(f"✅ {filename} (变更: {changes})")
                else:
                    results["failed"] += 1
                    results["details"].append(f"❌ {filename} ({message})")

            except Exception as e:
                results["failed"] += 1
                results["details"].append(f"❌ {filename}: {e}")
                self._log(f"处理文件 {filename} 时发生严重错误: {e}", "ERROR")
                traceback.print_exc()

            # --- 【修复：优化暂停机制 V2】 ---
            # 只有在批量处理多个文件（大于1个）且当前不是最后一个文件时，才执行暂停
            if total_files > 1 and i < total_files - 1:
                self._log(f"文件 {filename} 处理完毕，系统将暂停 90 秒... 您可以随时中止。", "INFO")
                
                # 优化的可中断延时：减少日志频率，每10秒更新一次
                for chunk in range(9):  # 9个10秒块
                    if self.abort_event.is_set():
                        self._log("在暂停期间收到中止信号，提前结束。", "WARNING")
                        break
                    
                    # 每10秒显示一次剩余时间
                    remaining = 90 - (chunk * 10)
                    if chunk == 0:
                        self._log(f"暂停中... 剩余约 {remaining} 秒", "DEBUG")
                    
                    # 每1秒检查一次中止信号，但不输出日志
                    for second in range(10):
                        if self.abort_event.is_set():
                            self._log("在暂停期间收到中止信号，提前结束。", "WARNING")
                            break
                        time.sleep(1)
                    
                    if self.abort_event.is_set():
                        break
                
                if not self.abort_event.is_set():
                    self._log("暂停完成，继续处理下一个文件。", "INFO")
            else:
                # 单文件处理或最后一个文件，无需暂停
                if total_files == 1:
                    self._log(f"文件 {filename} 处理完毕。", "SUCCESS")
                else:
                    self._log(f"最后一个文件 {filename} 处理完毕。", "SUCCESS")
            # --- 【暂停机制结束】 ---

        self._log("✅ 批量处理完成。", "SUCCESS")
        # 注意：由于 update_knowledge_base 内部处理了同步，这里不再需要最后的统一同步。
        return results


    def query(self, query: str) -> str:
        return self.query_knowledge_base(query)
    
    def clear_vector_database(self):
        """清空向量数据库（UI接口）"""
        self.chroma_client.clear_collection()
        self._log("✅ 向量数据库已清空。", "SUCCESS")

    def get_processed_documents(self) -> List[Dict]:
        """获取已处理的文档块信息，用于UI显示"""
        try:
            all_chunks = self.chroma_client.get_all_chunks()
            processed_chunks = []
            for chunk in all_chunks:
                metadata = chunk.get('metadata', {})
                processed_chunks.append({
                    'id': chunk.get('id', 'unknown'),
                    'title': metadata.get('title', '未知'),
                    'section_number': metadata.get('section_number', ''),
                    'source': metadata.get('source', ''),
                    'last_updated': metadata.get('last_updated', ''),
                })
            
            def natural_sort_key(item):
                try: return tuple(map(int, item['section_number'].split('.')))
                except: return (float('inf'),)
            processed_chunks.sort(key=natural_sort_key)
            return processed_chunks
        except Exception as e:
            self._log(f"获取处理文档失败: {e}", "ERROR")
            return []




    def get_version_history(self, limit=50):
        """获取最近的版本历史。"""
        return self.version_manager.get_version_history(limit=limit)

    def rollback_to_version(self, commit_hash: str) -> List[Dict]:
        """
        【UI同步修正】回退主文档到指定版本，并返回更新后的文档列表。
        """
        success = self.version_manager.rollback_to_version(commit_hash)
        if success:
            self.sync_vector_database() # 同步数据库
            return self.get_processed_documents() # 返回最新列表
        return [] # 失败则返回空列表

    def restore_template_handbook(self):
        """恢复手册为初始模板内容。"""
        initial_content = self._create_initial_handbook_content()
        with open(self.master_doc_path, 'w', encoding='utf-8') as f:
            f.write(initial_content)
        self.version_manager.commit_changes("feat: 恢复为模板南科手册")
        self.sync_vector_database()
        self._log("模板手册恢复并同步完成。", "SUCCESS")
    def set_log_callback(self, callback_func):
        """【修改后】设置用于UI显示的日志回调函数。"""
        self.ui_log_callback = callback_func
        self._log("日志回调已成功设置为外部UI函数。", "DEBUG")

    def test_llm_connection(self, provider: str = None) -> Tuple[bool, str]:
        """
        【V3 - 签名统一版】测试LLM连接 - 兼容UI调用
        """
        provider_to_use = provider or self.llm_provider
        
        try:
            # 直接使用现有的测试逻辑，而不是调用super()
            response = self.llm_service.call_llm(
                prompt="你好",
                system_prompt="你是一个助手。",
                provider=provider_to_use,
                use_json_output=False,
                max_retries=1
            )

            if response and "LLM调用失败" not in response:
                message = f"连接 {provider_to_use.upper()} 成功"
                self._log(message, "SUCCESS")
                return True, message
            else:
                message = f"连接 {provider_to_use.upper()} 失败"
                self._log(message, "ERROR")
                return False, message
                
        except Exception as ex:  # 重命名变量避免作用域问题
            message = f"测试LLM连接时发生异常: {ex}"
            self._log(message, "ERROR")
            return False, message

    def set_llm_provider(self, provider: str):
        """
        【V51 - 日志修复版】切换LLM提供商。
        """
        if provider in self.llm_configs:
            self.llm_provider = provider
            # 【关键修复】使用 self._log 而不是 self.log_callback
            self._log(f"✅ 已切换到 {provider.upper()} 提供商", "INFO")
        else:
            self._log(f"❌ 未知的LLM提供商: {provider}", "ERROR")
    def clear_llm_cache(self) -> int:
        """清空所有LLM调用的本地文件缓存。"""
        if not os.path.exists(self.cache_dir):
            self._log("缓存目录不存在，无需清理。", "INFO")
            return 0
        count = 0
        try:
            for filename in os.listdir(self.cache_dir):
                if filename.endswith('.json'):
                    file_path = os.path.join(self.cache_dir, filename)
                    os.remove(file_path)
                    count += 1
            self._log(f"✅ 成功清理 {count} 个缓存文件。", "SUCCESS")
        except Exception as e:
            self._log(f"❌ 清理缓存时出错: {e}", "ERROR")
        return count

    def clear_cache(self) -> bool:
        """
        清除系统缓存，包括LLM缓存、临时文件等
        
        Returns:
            bool: 清除操作是否成功
        """
        try:
            self._log("🗑️ 开始清除系统缓存...", "INFO")
            total_cleared = 0
            errors = []
            
            # 1. 清除 LLM 缓存
            try:
                llm_cache_count = self.clear_llm_cache()
                total_cleared += llm_cache_count
                self._log(f"  - LLM缓存: 清除了 {llm_cache_count} 个文件", "INFO")
            except Exception as e:
                error_msg = f"清除LLM缓存失败: {e}"
                errors.append(error_msg)
                self._log(f"  - ❌ {error_msg}", "ERROR")
            
            # 2. 清除临时文件
            try:
                temp_count = 0
                repo_path = os.path.abspath(os.path.dirname(__file__))
                temp_dirs = [
                    os.path.join(repo_path, 'temp'),
                    os.path.join(repo_path, 'tmp'),
                    os.path.join(repo_path, '.temp')
                ]
                
                for temp_dir in temp_dirs:
                    if os.path.exists(temp_dir):
                        for filename in os.listdir(temp_dir):
                            file_path = os.path.join(temp_dir, filename)
                            if os.path.isfile(file_path):
                                try:
                                    os.remove(file_path)
                                    temp_count += 1
                                except Exception as e:
                                    self._log(f"  - ⚠️ 无法删除临时文件 {filename}: {e}", "WARNING")
                
                total_cleared += temp_count
                self._log(f"  - 临时文件: 清除了 {temp_count} 个文件", "INFO")
            except Exception as e:
                error_msg = f"清除临时文件失败: {e}"
                errors.append(error_msg)
                self._log(f"  - ❌ {error_msg}", "ERROR")
            
            # 3. 清除版本管理临时文件
            try:
                version_temp_count = 0
                if hasattr(self, 'version_manager') and self.version_manager:
                    version_cache_dir = os.path.join(self.version_manager.repo_path, '.git', 'objects', 'tmp_*')
                    import glob
                    temp_files = glob.glob(version_cache_dir)
                    for temp_file in temp_files:
                        try:
                            if os.path.isfile(temp_file):
                                os.remove(temp_file)
                                version_temp_count += 1
                        except Exception as e:
                            self._log(f"  - ⚠️ 无法删除版本临时文件: {e}", "WARNING")
                
                total_cleared += version_temp_count
                if version_temp_count > 0:
                    self._log(f"  - 版本管理临时文件: 清除了 {version_temp_count} 个文件", "INFO")
            except Exception as e:
                error_msg = f"清除版本管理临时文件失败: {e}"
                errors.append(error_msg)
                self._log(f"  - ❌ {error_msg}", "ERROR")
            
            # 4. 清除 Python 缓存文件 (__pycache__)
            try:
                python_cache_count = 0
                repo_path = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
                
                for root, dirs, files in os.walk(repo_path):
                    # 清除 __pycache__ 目录
                    if '__pycache__' in dirs:
                        pycache_dir = os.path.join(root, '__pycache__')
                        try:
                            import shutil
                            shutil.rmtree(pycache_dir)
                            python_cache_count += 1
                            self._log(f"  - 清除了 Python 缓存目录: {pycache_dir}", "DEBUG")
                        except Exception as e:
                            self._log(f"  - ⚠️ 无法删除Python缓存目录 {pycache_dir}: {e}", "WARNING")
                    
                    # 清除 .pyc 文件
                    for file in files:
                        if file.endswith('.pyc'):
                            pyc_file = os.path.join(root, file)
                            try:
                                os.remove(pyc_file)
                                python_cache_count += 1
                            except Exception as e:
                                self._log(f"  - ⚠️ 无法删除.pyc文件 {file}: {e}", "WARNING")
                
                total_cleared += python_cache_count
                if python_cache_count > 0:
                    self._log(f"  - Python缓存: 清除了 {python_cache_count} 个文件/目录", "INFO")
            except Exception as e:
                error_msg = f"清除Python缓存失败: {e}"
                errors.append(error_msg)
                self._log(f"  - ❌ {error_msg}", "ERROR")
            
            # 汇总结果
            if errors:
                self._log(f"⚠️ 缓存清除完成，但遇到 {len(errors)} 个错误:", "WARNING")
                for error in errors:
                    self._log(f"  - {error}", "WARNING")
                self._log(f"📊 总计清除了 {total_cleared} 个文件/目录", "INFO")
                return False  # 有错误，返回False
            else:
                self._log(f"✅ 缓存清除完成！总计清除了 {total_cleared} 个文件/目录", "SUCCESS")
                return True  # 完全成功
                
        except Exception as e:
            self._log(f"❌ 清除缓存时发生严重错误: {e}", "ERROR")
            return False
    def validate_vector_database_completeness(self) -> Dict[str, Any]:
        """
        【【【最终修复版 - 集成原始代码逻辑】】】
        验证向量数据库的完整性，能够精确区分父/叶子章节，并返回更详细的报告。
        """
        try:
            self._log("🔍 开始验证向量数据库完整性 (增强版)...", "INFO")
            with open(self.master_doc_path, 'r', encoding='utf-8') as f:
                lines = f.readlines()
            doc_structure = self.md_service.get_document_structure(lines)

            if not doc_structure:
                return {"error": "无法获取文档结构"}

            all_chunks = self.chroma_client.get_all_chunks()
            chunks_by_section = {}
            for chunk in all_chunks:
                section_num = chunk.get('metadata', {}).get('section_number', 'unknown')
                if section_num not in chunks_by_section:
                    chunks_by_section[section_num] = []
                chunks_by_section[section_num].append(chunk)

            section_details = {}
            missing_leaf_sections = []
            parent_sections_count = 0
            leaf_sections_count = 0
            processed_sections_count = 0
            doc_section_numbers = set()

            for section in doc_structure:
                section_num = section.get('number', 'unknown')
                doc_section_numbers.add(section_num)
                is_leaf = not self.md_service.has_direct_children(section, doc_structure)
                
                if is_leaf:
                    leaf_sections_count += 1
                else:
                    parent_sections_count += 1

                chunk_count = len(chunks_by_section.get(section_num, []))
                if chunk_count > 0:
                    processed_sections_count += 1
                
                if is_leaf and chunk_count == 0:
                    missing_leaf_sections.append(section_num)
                
                section_details[section_num] = {
                    'title': section.get('title', '未知标题'),
                    'chunk_count': chunk_count,
                    'is_leaf': is_leaf 
                }

            orphaned_sections = [
                num for num in chunks_by_section 
                if num not in doc_section_numbers and num != 'unknown'
            ]
            
            issues_content = self._generate_issues_report(missing_leaf_sections, orphaned_sections, section_details)

            validation_report = {
                'section_details': section_details,
                'issues': issues_content,
                'statistics': {
                    'total_sections_in_doc': len(doc_structure),
                    'parent_sections_count': parent_sections_count,
                    'leaf_sections_count': leaf_sections_count,
                    'total_chunks': len(all_chunks), 
                    'processed_sections_count': processed_sections_count,
                    'missing_leaf_sections_count': len(missing_leaf_sections),
                    'orphaned_chunks_count': len(orphaned_sections)
                }
            }
            self._log(f"✅ 验证完成，覆盖率: {processed_sections_count}/{len(doc_structure)}", "SUCCESS")
            
            return validation_report
            
        except Exception as e:
            error_msg = f"验证数据库完整性时发生错误: {e}\n{traceback.format_exc()}"
            self._log(error_msg, "ERROR")
            return {"error": error_msg}

    def _generate_issues_report(self, missing_sections: List[str], orphaned_sections: List[str], section_details: Dict) -> str:
        """
        生成问题检测报告的文本内容。
        """
        issues_lines = []
        if missing_sections:
            issues_lines.extend([
                "⚠️ 发现缺失内容的叶子章节:",
                "-" * 30
            ])
            for section_num in sorted(missing_sections, key=self.md_service.section_sort_key):
                section_info = section_details.get(section_num, {})
                issues_lines.append(f"❌ {section_num} - {section_info.get('title', '未知标题')}")
            issues_lines.append("")
        
        if orphaned_sections:
            issues_lines.extend([
                "⚠️ 发现孤立的数据库块 (这些章节在当前手册中已不存在):",
                "-" * 30
            ])
            for section_num in sorted(orphaned_sections, key=self.md_service.section_sort_key):
                issues_lines.append(f"🔸 {section_num}")
            issues_lines.append("")
        
        if not missing_sections and not orphaned_sections:
            issues_lines.append("✅ 未发现数据完整性问题！")
        
        return "\n".join(issues_lines)

    def _section_sort_key(self, section_num: str) -> tuple:
        """
        为章节号生成排序键（UI兼容性函数）。
        """
        return self.md_service.section_sort_key(section_num)



    def list_log_sessions(self) -> List[Dict]:
        """【新增】获取所有已保存的日志会话列表，用于UI展示。"""
        sessions = []
        if not os.path.exists(self.log_dir):
            return []
        
        log_files = sorted(
            [f for f in os.listdir(self.log_dir) if f.endswith('.log')],
            reverse=True # 按时间倒序
        )

        for log_file in log_files:
            # 更新正则表达式以匹配新的文件名格式
            match = re.match(r"\[(\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2})\]_\[(.*)\]\.log", log_file)
            if match:
                sessions.append({
                    "filename": log_file,
                    "timestamp": match.group(1).replace('_', ' '),
                    "source": match.group(2)
                })
        return sessions

    def get_log_content(self, log_filename: str) -> Optional[str]:
        """【新增】获取指定日志文件的内容（不包含末尾的清单）。"""
        log_filepath = os.path.join(self.log_dir, log_filename)
        if not os.path.exists(log_filepath):
            self._log(f"请求的日志文件不存在: {log_filename}", "ERROR")
            return None
        
        try:
            with open(log_filepath, 'r', encoding='utf-8') as f:
                content = f.read()
            
            # 移除清单部分，只返回纯日志
            manifest_marker = "\n\n--- SESSION MANIFEST ---"
            if manifest_marker in content:
                return content.split(manifest_marker)[0]
            return content
        except Exception as e:
            self._log(f"读取日志文件 '{log_filename}' 失败: {e}", "ERROR")
            return None

    def delete_processing_session(self, log_filename: str) -> Dict:
        """【新增】删除一个处理会话，包括其日志和所有关联的LLM缓存。"""
        log_filepath = os.path.join(self.log_dir, log_filename)
        report = {
            "log_deleted": False,
            "caches_deleted_count": 0,
            "errors": []
        }
        if not os.path.exists(log_filepath):
            error_msg = f"日志文件不存在: {log_filename}"
            self._log(error_msg, "ERROR")
            report["errors"].append(error_msg)
            return report

        # 1. 读取清单，获取关联的缓存文件列表
        caches_to_delete = []
        try:
            with open(log_filepath, 'r', encoding='utf-8') as f:
                content = f.read()
            manifest_marker = "--- SESSION MANIFEST ---"
            if manifest_marker in content:
                manifest_json_str = content.split(manifest_marker)[1]
                manifest = json.loads(manifest_json_str)
                caches_to_delete = manifest.get("associated_caches", [])
        except Exception as e:
            error_msg = f"解析日志清单失败: {e}"
            self._log(error_msg, "ERROR")
            report["errors"].append(error_msg)

        # 2. 删除关联的缓存文件
        for cache_file in caches_to_delete:
            cache_filepath = os.path.join(self.cache_dir, cache_file)
            if os.path.exists(cache_filepath):
                try:
                    os.remove(cache_filepath)
                    report["caches_deleted_count"] += 1
                    self._log(f"  - 已删除关联缓存: {cache_file}", "DEBUG")
                except Exception as e:
                    error_msg = f"删除缓存文件 '{cache_file}' 失败: {e}"
                    self._log(error_msg, "ERROR")
                    report["errors"].append(error_msg)
        
        # 3. 删除日志文件本身
        try:
            os.remove(log_filepath)
            report["log_deleted"] = True
            self._log(f"会话已成功删除: {log_filename}", "SUCCESS")
        except Exception as e:
            error_msg = f"删除日志文件 '{log_filename}' 失败: {e}"
            self._log(error_msg, "ERROR")
            report["errors"].append(error_msg)

        return report

    def get_document_structure_for_ui(self) -> tuple[list, list]:
        """为UI提供最新的文档结构和行内容。"""
        try:
            # 【【【V2 - 修复版】】】
            # 直接使用 self 调用 DocumentProcessorMixin 中的方法
            with open(self.master_doc_path, 'r', encoding='utf-8') as f:
                lines = f.readlines()
            structure = self.md_service.get_document_structure(lines)
            return structure, lines
        except Exception as e:
            self._log(f"API错误 (get_document_structure_for_ui): {e}", "ERROR")
            return [], []

    def get_section_content_only_for_ui(self, section_number: str) -> Optional[str]:
        """
        【【【V3 - 调用路径修复版】】】
        根据章节号，获取该章节下的完整内容块（包含所有子章节）。
        """
        try:
            with open(self.master_doc_path, 'r', encoding='utf-8') as f:
                lines = f.readlines()
            
            # 【【【核心修复：直接使用 self 调用】】】
            structure = self.md_service.get_document_structure(lines)
            start_idx, end_idx = self.md_service.get_block_indices(structure, section_number)

            if start_idx == -1:
                self._log(f"API错误 (get_section_content_only_for_ui): 找不到章节 {section_number}", "ERROR")
                return None

            # 从标题行的下一行开始，获取到整个块的末尾
            if start_idx + 1 < end_idx:
                return "".join(lines[start_idx + 1 : end_idx])
            else:
                return ""

        except Exception as e:
            self._log(f"API错误 (get_section_content_only_for_ui): {e}\n{traceback.format_exc()}", "ERROR")
            return None

# 文件: api_interface.py
# 函数: replace_section_content_only_for_ui (完整替换)

    def replace_section_content_only_for_ui(self, section_number: str, new_content: str) -> bool:
        """【【【V3 - 增量同步版】】】只替换章节的正文内容，并触发增量同步。"""
        try:
            with open(self.master_doc_path, 'r', encoding='utf-8') as f:
                lines = f.readlines()

            structure = self.md_service.get_document_structure(lines)
            section_index = next((i for i, s in enumerate(structure) if s.get('number') == section_number), -1)

            if section_index == -1: return False

            content_start, content_end = self.md_service.get_section_own_content_indices(lines, structure, section_index)
            
            del lines[content_start:content_end]
            
            new_content_lines = new_content.splitlines(True)
            # 确保内容块后有适当的空行
            if not new_content.strip().endswith('\n'):
                 new_content_lines.append('\n\n')
            else:
                 new_content_lines.append('\n')

            lines[content_start:content_start] = new_content_lines
            
            with open(self.master_doc_path, 'w', encoding='utf-8') as f:
                f.writelines(lines)
            
            self._log(f"章节 {section_number} 内容已通过编辑器更新。", "SUCCESS")
            
            # --- 【核心修改】 ---
            # 调用新的增量同步触发器，而不是全局同步
            self.trigger_background_section_sync(
                section_number=section_number,
                reason=f"UI编辑器保存了章节 {section_number} 的内容"
            )
            # --- 【修改结束】 ---
            
            return True
        except Exception as e:
            self._log(f"API错误 (replace_section_content_only_for_ui): {e}\n{traceback.format_exc()}", "ERROR")
            return False

# 文件: api_interface.py
# (请用下面这两个版本完整替换旧的函数)

    def rename_section_for_ui(self, section_number: str, new_title: str) -> bool:
        """【【【V3 - 增量同步版】】】重命名指定章节标题，并触发元数据增量同步。"""
        try:
            with open(self.master_doc_path, 'r', encoding='utf-8') as f:
                lines = f.readlines()

            structure = self.md_service.get_document_structure(lines)
            section = next((s for s in structure if s.get('number') == section_number), None)
            if not section: return False

            line_index = section['start_line']
            
            header_hashes = '#' * section['level']
            new_line = f"{header_hashes} {section_number} {new_title}\n"
            
            lines[line_index] = new_line
            
            with open(self.master_doc_path, 'w', encoding='utf-8') as f:
                f.writelines(lines)
            
            self._log(f"章节 {section_number} 已重命名为 '{new_title}'。", "SUCCESS")
            
            # --- 【核心修改】 ---
            # 调用新的“重命名”增量同步触发器
            self.trigger_background_section_rename_sync(
                section_number=section_number,
                new_title=new_title,
                reason=f"UI编辑器重命名了章节 {section_number}"
            )
            # --- 【修改结束】 ---
            
            return True
        except Exception as e:
            self._log(f"API错误 (rename_section_for_ui): {e}", "ERROR")
            return False

# 文件: api_interface.py
# (请用这个版本完整替换旧的 delete_section_for_ui 函数)

# 文件: api_interface.py
# (请用下面的版本替换您已有的 delete_section_for_ui 函数)

    def delete_section_for_ui(self, section_number: str) -> bool:
        """【【【V4 - 孤立块修复版】】】删除指定章节及其所有子章节，并触发批量删除增量同步。"""
        try:
            with open(self.master_doc_path, 'r', encoding='utf-8') as f:
                lines = f.readlines()
            
            structure = self.md_service.get_document_structure(lines)

            numbers_to_delete = [
                s['number'] for s in structure 
                if s.get('number', '').startswith(section_number)
            ]
            
            if not numbers_to_delete:
                self._log(f"在结构中未找到要删除的章节 {section_number}，操作中止。", "WARNING")
                return False

            # --- 【【【核心修复：使用md_service的公共方法】】】 ---
            start_idx, end_idx = self.md_service.get_block_indices(structure, section_number)
            if start_idx == -1: return False
            del lines[start_idx:end_idx]
            
            with open(self.master_doc_path, 'w', encoding='utf-8') as f:
                f.writelines(lines)
            
            self._log(f"章节 {section_number} 及其子章节已从文件中删除。", "SUCCESS")
            
            self.trigger_background_batch_delete_sync(
                section_numbers=numbers_to_delete,
                reason=f"UI编辑器删除了章节 {section_number} 及其所有子章节"
            )
            
            return True
        except Exception as e:
            self._log(f"API错误 (delete_section_for_ui): {e}", "ERROR")
            return False
    def abort_processing(self):
        """设置中止事件，用于从UI安全地停止后台任务。"""
        self._log("...接收到来自UI的中止信号...", "WARNING")
        if hasattr(self, 'abort_event'):
            self.abort_event.set()
        if hasattr(self, 'pause_event'):
            self.pause_event.set() 

    def trigger_background_sync(self, reason: str = "No reason provided"):
        """
        【【【死锁修复版】】】
        启动一个后台线程来执行耗时的同步操作（同步向量库和生成大纲）。
        - 核心修复: 移除了包裹整个任务的 with self.log_lock，因为它会导致死锁。
                    _log 函数自身是线程安全的，外部调用者无需加锁。
        """
        self._log(f"后台同步已触发 (原因: {reason})，开始执行...", "INFO")
        
        def sync_worker():
            try:
                # --- 【核心修复：移除了外层的 with self.log_lock:】 ---
                self._log("  - [后台任务] 开始同步向量数据库...", "DEBUG")
                self.sync_vector_database()
                self._log("  - [后台任务] 向量数据库同步完成。", "DEBUG")

                self._log("  - [后台任务] 开始重新生成大纲...", "DEBUG")
                self.md_service.generate_and_save_outline()
                self._log("  - [后台任务] 大纲生成完成。", "DEBUG")

                self._log("✅ 后台同步任务全部完成。", "SUCCESS")
            except Exception as e:
                self._log(f"❌ 后台同步任务发生严重错误: {e}\n{traceback.format_exc()}", "ERROR")

        sync_thread = threading.Thread(target=sync_worker, daemon=True)
        sync_thread.start()


# 文件: api_interface.py

    def trigger_background_section_sync(self, section_number: str, reason: str):
        """
        【新增功能】启动一个后台线程来对单个章节执行增量同步。
        """
        self._log(f"后台增量同步已触发 (章节: {section_number}, 原因: {reason})，开始执行...", "INFO")
        
        def sync_section_worker():
            try:

                self.md_service.sync_section_to_vector_db(section_number)
            except Exception as e:
                self._log(f"❌ 后台增量同步任务发生严重错误: {e}\n{traceback.format_exc()}", "ERROR")

        sync_thread = threading.Thread(target=sync_section_worker, daemon=True)
        sync_thread.start()


    def trigger_background_section_rename_sync(self, section_number: str, new_title: str, reason: str):
        """【新增】启动后台线程，对单个章节执行元数据（重命名）增量同步。"""
        self._log(f"后台重命名同步已触发 (章节: {section_number}, 原因: {reason})，开始执行...", "INFO")
        
        def sync_rename_worker():
            try:
                # 【核心修复】通过 self.md_service 调用正确的方法
                self.md_service.update_section_metadata_in_vector_db(section_number, new_title)
            except Exception as e:
                self._log(f"❌ 后台重命名同步任务发生严重错误: {e}\n{traceback.format_exc()}", "ERROR")

        sync_thread = threading.Thread(target=sync_rename_worker, daemon=True)
        sync_thread.start()

    def trigger_background_section_delete_sync(self, section_number: str, reason: str):
        """【新增】启动后台线程，对单个章节执行删除增量同步。"""
        self._log(f"后台删除同步已触发 (章节: {section_number}, 原因: {reason})，开始执行...", "INFO")
        
        def sync_delete_worker():
            try:
                # 调用第一步创建的删除核心函数
                self.delete_section_from_vector_db(section_number)
            except Exception as e:
                self._log(f"❌ 后台删除同步任务发生严重错误: {e}\n{traceback.format_exc()}", "ERROR")

        sync_thread = threading.Thread(target=sync_delete_worker, daemon=True)
        sync_thread.start()
    def trigger_background_batch_delete_sync(self, section_numbers: List[str], reason: str):
        """【新增】启动后台线程，对一个章节列表执行批量删除增量同步。"""
        self._log(f"后台批量删除同步已触发 (原因: {reason})，开始执行...", "INFO")
        
        def sync_batch_delete_worker():
            try:
                self.delete_sections_from_vector_db(section_numbers)
            except Exception as e:
                self._log(f"❌ 后台批量删除同步任务发生严重错误: {e}\n{traceback.format_exc()}", "ERROR")

        sync_thread = threading.Thread(target=sync_batch_delete_worker, daemon=True)
        sync_thread.start()

    def add_new_section_for_ui(self, parent_number: str, new_title: str) -> bool:
        """【新增API】在指定父章节下创建一个新的叶子章节。"""
        try:
            with open(self.master_doc_path, 'r', encoding='utf-8') as f:
                lines = f.readlines()

            structure = self.md_service.get_document_structure(lines)
            parent_section = next((s for s in structure if s.get('number') == parent_number), None)
            if not parent_section:
                self._log(f"API错误 (add_new_section): 找不到父章节 {parent_number}", "ERROR")
                return False
            
            parent_level = parent_section.get('level', 1)
            new_level = parent_level + 1

            # --- 【【【核心修复：通过md_service.modifier调用】】】 ---
            new_number = self.md_service.get_next_available_number(structure, parent_number, new_level)
            insertion_point = self.md_service.find_insertion_point(lines, structure, parent_number, new_level)
            
            if insertion_point == -1: return False

            header_hashes = '#' * new_level
            # --- 【【【核心修复：通过md_service.modifier调用】】】 ---
            new_section_block = self.md_service.create_clean_section_block(header_hashes, new_number, new_title, content=None)
            
            lines[insertion_point:insertion_point] = new_section_block

            with open(self.master_doc_path, 'w', encoding='utf-8') as f:
                f.writelines(lines)
            
            self._log(f"✅ 成功在章节 {parent_number} 下创建新章节: {new_number} {new_title}", "SUCCESS")
            return True
        except Exception as e:
            self._log(f"API错误 (add_new_section_for_ui): {e}\n{traceback.format_exc()}", "ERROR")
            return False
    def refresh_outline_for_ui(self) -> bool:
        """【新增API】为UI刷新并保存最新的文档大纲。"""
        try:
            self._log("API Call: refresh_outline_for_ui", "INFO")
            # 在内部调用正确的、重构后的方法
            self.md_service.generate_and_save_outline()
            return True
        except Exception as e:
            self._log(f"API错误 (refresh_outline_for_ui): {e}\n{traceback.format_exc()}", "ERROR")
            return False        
    def set_processing_mode(self, is_parallel: bool):
        """【新增API】设置文档处理模式（并行或串行）。"""
        try:
            new_mode = 'parallel' if is_parallel else 'serial'
            self.processing_mode = new_mode
            self._log(f"✅ 处理模式已切换为: {'并行' if is_parallel else '串行'}模式。", "SUCCESS")
        except Exception as e:
            self._log(f"❌ 切换处理模式失败: {e}", "ERROR")        