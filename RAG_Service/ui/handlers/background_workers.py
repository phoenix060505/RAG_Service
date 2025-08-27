import traceback
import os
import time
from pathlib import Path
from datasets import Dataset
from ragas import evaluate
from ragas.metrics import faithfulness, answer_relevancy, context_recall, context_precision
from langchain_openai import OpenAIEmbeddings 
from core.ragas_service import RagasService 
import pandas as pd
class BackgroundWorkers:
    def __init__(self, app):
        self.app = app

    def _initialize_backend_worker(self):
        """在后台线程中执行，不会阻塞UI。"""
        try:
            from intelligent_integrator import IntelligentIntegrator
            self.app.log_message_from_thread("🔄 正在初始化知识库 (后台线程)...", "INFO")
            
            integrator = IntelligentIntegrator(project_root=self.app.project_root)

            
            self.app.message_queue.put(("backend_ready", integrator))
            self.app.log_message_from_thread("✅ 知识库初始化完成 (后台线程)", "SUCCESS")

        except Exception as e:
            error_details = traceback.format_exc()
            error_message = f"系统初始化失败: {e}\n\n详细信息:\n{error_details}"
            self.app.message_queue.put(("backend_failed", error_message))
            

    def _test_llm_worker(self):
        try:
            # 【核心修复】正确解包函数返回的元组 (success, message)
            provider = self.app.selected_llm.get()
            success, message = self.app.knowledge_base.test_llm_connection(provider)
            
            # 现在 if success: 将会根据返回的布尔值正确判断
            if success:
                # 成功日志已在 test_llm_connection 内部打印，这里只处理UI弹窗
                self.app.root.after(0, lambda: self.app.show_message("showinfo", "LLM连接成功", message))
            else:
                # 失败日志已在 test_llm_connection 内部打印，这里只处理UI弹窗
                self.app.root.after(0, lambda: self.app.show_message("showerror", "LLM连接失败", message))
        except Exception as e:
            self.app.log_message_from_thread(f"测试LLM连接时发生异常: {e}", "ERROR")
            self.app.root.after(0, lambda: self.app.show_message("showerror", "LLM测试异常", f"测试时发生错误: {e}"))

    def _test_reranker_worker(self):
        """在后台执行Reranker连接测试的工作线程。"""
        try:
            success, message = self.app.knowledge_base.test_reranker_connection()
            if success:
                self.app.log_message_from_thread(f"✅ 成功连接到 Reranker 服务！", "SUCCESS")
                self.app.root.after(0, lambda: self.app.show_message("showinfo", "Reranker连接成功", f"成功连接到 Reranker 服务！\n\n{message}"))
            else:
                self.app.log_message_from_thread(f"❌ 无法连接到 Reranker 服务。", "ERROR")
                self.app.root.after(0, lambda: self.app.show_message("showerror", "Reranker连接失败", f"无法连接到 Reranker 服务。\n\n{message}"))
        except Exception as e:
            self.app.log_message_from_thread(f"测试Reranker连接时发生异常: {e}", "ERROR")
            self.app.root.after(0, lambda: self.app.show_message("showerror", "Reranker测试异常", f"测试时发生错误: {e}"))
            
    def _live_queue_worker(self):
        """动态处理队列的工作线程"""
        self.app.is_worker_running = True
        self.app.log_message_from_thread("✅ 动态处理工人已启动...", "INFO")

        while True:
            file_to_process = None
            with self.app.queue_lock:
                if self.app.file_queue:
                    file_to_process = self.app.file_queue.pop(0)
                else:
                    break
            
            if file_to_process:
                try:
                    filename = os.path.basename(file_to_process)
                    self.app.log_message_from_thread(f"▶️ 开始处理: {filename}", "INFO")
                    
                    self.app.knowledge_base.import_documents_batch([file_to_process])
                    self.app.message_queue.put(("file_processed", file_to_process))

                    with self.app.queue_lock: is_last_file = not self.app.file_queue
                    
                    if not is_last_file:
                        self.app.log_message_from_thread(f"文件 {filename} 处理完毕，系统将暂停 90 秒...", "INFO")
                        time.sleep(90)
                        self.app.log_message_from_thread("暂停完成，继续处理下一个文件。", "INFO")
                except Exception:
                    self.app.log_message_from_thread(f"处理文件 {file_to_process} 时出错:\n{traceback.format_exc()}", "ERROR")
                    self.app.message_queue.put(("file_processed", file_to_process))

        self.app.is_worker_running = False
        self.app.log_message_from_thread("队列已处理完毕，工人休眠。💤", "SUCCESS")
        buttons_to_enable = ['import_file', 'import_folder', 'plus', 'sync', 'restore', 'start_processing', 'clear_queue']
        self.app.message_queue.put(("end_operation", buttons_to_enable))

    def _sync_worker(self, disabled_buttons):
        with self.app.backend_lock:
            try:
                self.app.log_message_from_thread("🔄 开始同步向量数据库...", "INFO")
                if self.app.is_processing_paused:
                    self.app.log_message_from_thread("同步操作已暂停。", "WARNING")
                    return
                
                result = self.app.knowledge_base.sync_vector_database()
                if result is not None:
                    self.app.log_message_from_thread(f"✅ 同步完成！共处理 {len(result)} 个文档块", "SUCCESS")
                    self.app.root.after(0, lambda: self.app.show_message("showinfo", "同步完成", f"向量数据库同步成功！\n共处理了 {len(result)} 个文档块。"))
                else:
                    self.app.log_message_from_thread("❌ 同步失败", "ERROR")
                    self.app.root.after(0, lambda: self.app.show_message("showerror", "同步失败", "向量数据库同步失败。"))
            except Exception as e:
                self.app.log_message_from_thread(f"同步时发生严重错误: {e}\n{traceback.format_exc()}", "ERROR")
                self.app.root.after(0, lambda: self.app.show_message("showerror", "同步错误", f"同步时发生严重错误：\n{str(e)}"))
            finally:
                self.app.root.after(0, lambda: self.app.end_long_operation(disabled_buttons))

    def _query_worker(self, query: str):
        answer = f"抱歉，处理您的问题时发生了内部错误，请查看系统日志。"
        try:
            with self.app.backend_lock:
                answer = self.app.knowledge_base.query(query)
            self.app.message_queue.put(("display_answer", answer))
        except Exception as e:
            self.app.log_message_from_thread(f"查询过程中发生严重错误: {e}\n{traceback.format_exc()}", "ERROR")
            self.app.message_queue.put(("display_answer", answer))
        finally:
            self.app.root.after(0, lambda: self.app.nav_buttons['submit_query'].config(state='normal'))


    def _rollback_worker(self, commit_hash):
        self.app.log_message_from_thread(f"开始回退到版本 {commit_hash[:7]}...", "INFO")
        success = self.app.knowledge_base.rollback_to_version(commit_hash)
        if success:
            self.app.log_message_from_thread("✅ 回退成功！", "SUCCESS")
            self.app.root.after(0, lambda: self.app.show_message("showinfo", "回退成功", "文件已恢复到指定版本。"))
        else:
            self.app.log_message_from_thread("❌ 回退失败", "ERROR")
            self.app.root.after(0, lambda: self.app.show_message("showerror", "回退失败", "文件回退操作失败。"))

    def _restore_worker(self):
        try:
            self.app.log_message_from_thread("🔄 开始恢复模板手册...", "INFO")
            self.app.knowledge_base.restore_template_handbook()
            self.app.log_message_from_thread("✅ 模板手册恢复成功！", "SUCCESS")
            self.app.message_queue.put(("refresh_preview", None))
            self.app.root.after(0, lambda: self.app.show_message("showinfo", "恢复成功", "手册已成功恢复为模板内容！"))
        except Exception:
            self.app.log_message_from_thread(f"恢复时发生严重错误:\n{traceback.format_exc()}", "ERROR")
            self.app.root.after(0, lambda: self.app.show_message("showerror", "恢复失败", f"恢复时发生错误。"))

    def _clear_cache_worker(self):
        try:
            self.app.log_message_from_thread("🗑️ 开始清除系统缓存...", "INFO")
            success = self.app.knowledge_base.clear_cache()
            if success:
                self.app.log_message_from_thread("✅ 缓存清除成功！", "SUCCESS")
                self.app.root.after(0, lambda: self.app.show_message("showinfo", "清除完成", "所有缓存已成功清除！"))
            else:
                self.app.log_message_from_thread("⚠️ 缓存清除时遇到问题", "WARNING")
                self.app.root.after(0, lambda: self.app.show_message("showwarning", "清除部分完成", "缓存清除时遇到一些问题。"))
        except Exception as e:
            self.app.log_message_from_thread(f"清除缓存时发生严重错误: {e}", "ERROR")
            self.app.root.after(0, lambda: self.app.show_message("showerror", "清除失败", f"清除缓存时发生错误:\n\n{str(e)}"))

    def _delete_sessions_worker(self, filenames: list):
        try:
            success_count, fail_count, total_caches_deleted = 0, 0, 0
            for idx, filename in enumerate(filenames, 1):
                try:
                    self.app.log_message_from_thread(f"  [{idx}/{len(filenames)}] 正在删除: {filename}", "INFO")
                    report = self.app.knowledge_base.delete_processing_session(filename)
                    if report.get("log_deleted"):
                        success_count += 1
                        total_caches_deleted += report.get('caches_deleted_count', 0)
                    else: fail_count += 1
                except Exception: fail_count += 1
            
            if success_count > 0: self.app.log_message_from_thread(f"✅ 批量删除完成：成功 {success_count} 个", "SUCCESS")
            else: self.app.log_message_from_thread(f"❌ 批量删除失败：所有 {fail_count} 个都未能删除", "ERROR")
            self.app.message_queue.put(("refresh_sessions", None))
            
            def final_ui_update():
                self.app.selected_count_label.config(text="")
                if success_count > 0 and fail_count == 0: self.app.show_message("showinfo", "删除成功", f"成功删除 {success_count} 个会话。")
                elif success_count > 0 and fail_count > 0: self.app.show_message("showwarning", "部分成功", f"成功删除 {success_count} 个，失败 {fail_count} 个。")
                else: self.app.show_message("showerror", "删除失败", f"所有 {fail_count} 个会话都未能删除。")
            self.app.root.after(0, final_ui_update)
        except Exception as e:
            self.app.log_message_from_thread(f"批量删除时发生严重错误: {e}\n{traceback.format_exc()}", "ERROR")
            self.app.root.after(0, lambda: self.app.show_message("showerror", "删除失败", f"批量删除失败：{e}"))

    def _rename_section_worker(self, section_number, new_title):
        success = self.app.knowledge_base.rename_section_for_ui(section_number, new_title)
        def final_ui_update():
            if success:
                self.app.show_message("showinfo", "成功", "章节已重命名！目录将刷新。")
                self.app.event_handlers._load_structure_for_editing()
                self.app.editing_status_label.config(text=f"重命名成功: {section_number} {new_title}")
            else:
                self.app.show_message("showerror", "失败", "重命名失败，请检查系统日志。")
        self.app.root.after(0, final_ui_update)

    def _delete_section_worker(self, section_number):
        success = self.app.knowledge_base.delete_section_for_ui(section_number)
        def final_ui_update():
            if success:
                self.app.show_message("showinfo", "成功", "章节已删除！目录将刷新。")
                self.app.section_editor.config(state="normal")
                self.app.section_editor.delete("1.0", "end")
                self.app.section_editor.config(state="disabled")
                self.app.event_handlers._load_structure_for_editing()
            else:
                self.app.show_message("showerror", "失败", "删除失败，请检查系统日志。")
        self.app.root.after(0, final_ui_update)

    def _add_section_worker(self, parent_number: str, new_title: str):
        success = self.app.knowledge_base.add_new_section_for_ui(parent_number, new_title)
        def final_ui_update():
            if success:
                self.app.show_message("showinfo", "成功", "新章节已创建！目录将自动刷新。")
                self.app.event_handlers._load_structure_for_editing()
            else:
                self.app.show_message("showerror", "失败", "创建新章节失败，请检查系统日志。")
        self.app.root.after(0, final_ui_update)

    def _reorganize_numbering_worker(self):
        try:
            success, message = self.app.knowledge_base.reorganize_document_numbering()
            def final_ui_update():
                if success:
                    self.app.log_message(f"✅ {message}", "SUCCESS")
                    self.app.show_message("showinfo", "操作成功", message)
                    self.app.event_handlers._load_structure_for_editing()
                else:
                    self.app.log_message(f"❌ {message}", "ERROR")
                    self.app.show_message("showerror", "操作失败", message)
            self.app.root.after(0, final_ui_update)
        except Exception as e:
            self.app.log_message(f"重新整理编号时发生未知UI层错误: {e}\n{traceback.format_exc()}", "CRITICAL")
            self.app.root.after(0, lambda: self.app.show_message("showerror", "严重错误", f"执行重新编号时发生严重错误：\n{e}"))

    def _generate_test_cases_worker(self, doc_path: str, num_cases: int):
        """后台生成测试用例的工作线程（新版）。"""
        try:
            self.app.log_message_from_thread(f"🤖 开始委派 RagasService 生成 {num_cases} 个测试用例...", "INFO")
            
            ragas_svc = RagasService(self.app.knowledge_base)
            
            test_df = ragas_svc.generate_testset(doc_path, num_cases)
            
            self.app.log_message_from_thread(f"✅ RagasService 成功返回 {len(test_df)} 个测试用例！", "SUCCESS")
            
            self.app.message_queue.put(("test_cases_generated", test_df))


        except Exception as e:
            error_msg = f"自动生成测试用例时发生严重错误: {e}\n{traceback.format_exc()}"
            self.app.log_message_from_thread(error_msg, "ERROR")
            self.app.root.after(0, lambda e=e: self.app.show_message("showerror", "生成失败", f"生成时发生错误：\n{e}"))
        finally:
            self.app.message_queue.put(("end_operation", ['generate_cases_btn', 'edit_cases_btn', 'start_ragas']))

    def _ragas_evaluation_worker(self, selected_cases: list):
        """执行Ragas评估的后台线程（新版，接收选中用例）。"""
        try:
            test_set = selected_cases
            provider = self.app.selected_llm.get()
            self.app.log_message_from_thread(f"开始委派 RagasService 对 {len(test_set)} 个选中用例执行评估...", "INFO")

            ragas_svc = RagasService(self.app.knowledge_base)

            result_df = ragas_svc.run_evaluation(test_set, provider)
            
            self.app.message_queue.put(("ragas_result_ready", result_df))

        except Exception as e:
            error_msg = f"Ragas评估过程中发生严重错误: {e}\n{traceback.format_exc()}"
            self.app.log_message_from_thread(error_msg, "ERROR")
            self.app.root.after(0, lambda e=e: self.app.show_message("showerror", "评估失败", f"评估时发生错误：\n{e}"))
        finally:
            self.app.message_queue.put(("end_operation", ['start_ragas', 'edit_cases_btn', 'generate_cases_btn']))
    