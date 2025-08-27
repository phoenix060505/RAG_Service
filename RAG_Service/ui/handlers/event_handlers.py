import tkinter as tk
import ttkbootstrap as ttk
from tkinter import filedialog, messagebox
import threading
import os
import sys
import json
import traceback
from pathlib import Path
from ui.components.test_case_editor import TestCaseEditor
import tkinter.simpledialog as simpledialog
import threading
class EventHandlers:
    def __init__(self, app):
        self.app = app

    def _on_window_closing(self):
        """窗口关闭事件处理"""
        try:
            self.app.root.destroy()
        except Exception as e:
            print(f"[ERROR] 窗口关闭时出错: {e}")

    def test_llm_connection(self):
        if not self.app.knowledge_base: return self.app.show_message("showerror", "系统错误", "知识库未初始化")
        provider = self.app.selected_llm.get()
        self.app.log_message_from_thread(f"正在测试到 {provider.upper()} 的连接...", "INFO")
        threading.Thread(target=self.app.workers._test_llm_worker, daemon=True).start()

    def test_reranker_connection(self):
        if not self.app.knowledge_base: return self.app.show_message("showerror", "系统错误", "知识库未初始化")
        self.app.log_message_from_thread(f"正在测试到 Reranker 服务的连接...", "INFO")
        threading.Thread(target=self.app.workers._test_reranker_worker, daemon=True).start()

    def toggle_processing_mode(self):
        if not self.app.knowledge_base:
            # 如果知识库未初始化，撤销UI操作
            self.app.parallel_processing_var.set(not self.app.parallel_processing_var.get())
            return
        
        is_parallel = self.app.parallel_processing_var.get()
        # 【核心修复】调用新的、安全的公共API接口，而不是直接修改属性
        self.app.knowledge_base.set_processing_mode(is_parallel)
        
    def import_documents(self):
        if not self.app.knowledge_base: return
        file_paths = filedialog.askopenfilenames(title="选择要导入的文档 (可多选)", filetypes=[("支持的文档", "*.txt *.md *.pdf"), ("所有文件", "*.*")])
        if file_paths:
            with self.app.queue_lock: self.app.file_queue = list(file_paths)
            self.app.log_message(f"已选择 {len(self.app.file_queue)} 个文件，旧队列已清空。", "INFO")
            self._update_queue_status()

    def append_documents(self):
        if not self.app.knowledge_base: return
        file_paths = filedialog.askopenfilenames(title="选择要追加的文档 (可多选)", filetypes=[("支持的文档", "*.txt *.md *.pdf"), ("所有文件", "*.*")])
        if file_paths:
            with self.app.queue_lock:
                new_files = [fp for fp in file_paths if fp not in self.app.file_queue]
                if new_files: self.app.file_queue.extend(new_files)
            if new_files:
                self.app.log_message(f"成功追加 {len(new_files)} 个新文件到队列。", "SUCCESS")
                self._update_queue_status()

    def import_folders(self):
        if not self.app.knowledge_base: return
        all_folders = []
        folder = filedialog.askdirectory(title="请选择要导入的文件夹")
        if not folder: return
        all_folders.append(folder)
        
        while messagebox.askyesno("继续选择？", f"已选择 {len(all_folders)} 个文件夹。\n是否要继续添加？"):
            folder = filedialog.askdirectory(title=f"已选 {len(all_folders)} 个 | 请选择下一个")
            if not folder: break
            if folder not in all_folders: all_folders.append(folder)
        
        if not all_folders: return
        
        all_files = []
        supported = (".txt", ".md", ".markdown", ".pdf")
        for folder in all_folders:
            for root, _, files in os.walk(folder):
                for file in files:
                    if file.lower().endswith(supported):
                        full_path = os.path.join(root, file)
                        if full_path not in all_files: all_files.append(full_path)
        
        if all_files:
            if messagebox.askyesno("确认导入", f"共找到 {len(all_files)} 个文件。\n确定要将它们加入处理队列吗？\n（这将清空当前队列）"):
                with self.app.queue_lock: self.app.file_queue = all_files
                self.app.log_message(f"✅ 已将 {len(all_files)} 个文件加入队列", "SUCCESS")
                self._update_queue_status()
                if not self.app.is_worker_running and messagebox.askyesno("开始处理？", "文件已入队。是否立即开始处理？"):
                    self.start_processing_queue()
        else:
            messagebox.showwarning("未找到文件", f"在所选文件夹中未找到任何支持的文件。")
            
    def manage_file_queue_ui(self):
        if not self.app.file_queue: return messagebox.showinfo("队列为空", "当前没有待处理的文件。")
        win = ttk.Toplevel(master=self.app.root, title="文件处理队列管理")
        win.geometry("800x500")
        listbox = tk.Listbox(win, selectmode=tk.EXTENDED)
        listbox.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        for file_path in self.app.file_queue: listbox.insert(tk.END, file_path)

        def remove_selected():
            selected_indices = list(listbox.curselection())
            if not selected_indices: return
            for index in reversed(selected_indices):
                file_to_remove = listbox.get(index)
                listbox.delete(index)
                with self.app.queue_lock:
                    if file_to_remove in self.app.file_queue: self.app.file_queue.remove(file_to_remove)
            self._update_queue_status()
        
        listbox.bind("<Delete>", lambda e: remove_selected())
        ttk.Button(win, text="删除选中", command=remove_selected).pack(pady=5)
        ttk.Button(win, text="完成", command=win.destroy).pack(pady=5)
        win.transient(self.app.root); win.grab_set(); self.app.root.wait_window(win)

    def clear_file_queue(self):
        with self.app.queue_lock: self.app.file_queue.clear()
        self._update_queue_status()
        self.app.log_message("文件处理队列已清空。", "INFO")
        
    def start_processing_queue(self):
        if not self.app.file_queue: return messagebox.showwarning("队列为空", "没有待处理的文件。")
        if self.app.is_worker_running: return self.app.log_message("工人已在处理中...", "INFO")
        buttons_to_disable = ['import_file', 'import_folder', 'sync', 'restore', 'start_processing']
        self.app.start_long_operation(buttons_to_disable, is_determinate=True)
        threading.Thread(target=self.app.workers._live_queue_worker, daemon=True).start()

    def _update_queue_status(self):
        with self.app.queue_lock: count = len(self.app.file_queue)
        self.app.queue_status_label.config(text=f"队列中: {count} 个文件")
        state = "normal" if count > 0 else "disabled"
        if not self.app.is_worker_running: self.app.nav_buttons['start_processing'].config(state=state)
        self.app.nav_buttons['clear_queue'].config(state=state)
        
    def show_handbook_outline_ui(self):
        try:
            # 1. 【核心修复】调用我们为UI创建的、稳定且公开的API接口
            success = self.app.knowledge_base.refresh_outline_for_ui()
            
            # 2. 检查API调用是否成功执行
            if not success:
                # 如果API内部处理了错误并返回False，我们在这里可以明确地提示用户
                messagebox.showerror("操作失败", "生成大纲的核心逻辑执行失败，请检查程序日志获取详细信息。")
                return

            # 3. 读取生成好的大纲文件并显示
            with open(self.app.knowledge_base.outline_path, 'r', encoding='utf-8') as f: 
                outline_data = json.load(f)
            self._show_outline_tree_dialog("手册大纲", outline_data)

        except Exception as e:
            # 捕获文件读取、JSON解析或其他意外异常
            messagebox.showerror("大纲读取失败", f"读取或显示大纲时发生意外错误: {e}")
            # 在控制台打印详细的错误堆栈，方便调试
            traceback.print_exc()

    def show_processed_documents_ui(self):
        if not self.app.knowledge_base: return messagebox.showerror("系统错误", "知识库未初始化")
        self.app.log_message_from_thread("正在进行数据库完整性验证...", "INFO")
        def worker():
            try:
                report = self.app.knowledge_base.validate_vector_database_completeness()
                if report.get('error'): return self.app.root.after(0, lambda: messagebox.showerror("验证失败", report['error']))
                if report.get('statistics', {}).get('total_chunks', 0) == 0: return self.app.root.after(0, lambda: messagebox.showinfo("无数据", "向量数据库为空。"))
                self.app.root.after(0, lambda: self._show_database_validation_dialog(report))
            except Exception as e:
                self.app.root.after(0, lambda: messagebox.showerror("验证异常", f"验证时发生错误: {e}"))
        threading.Thread(target=worker, daemon=True).start()
        
    def sync_vector_db(self):
        if not self.app.knowledge_base: return messagebox.showerror("系统错误", "知识库未初始化")
        if not messagebox.askyesno("确认同步", "这将重新构建整个向量数据库，可能需要较长时间。确定吗？"): return
        buttons_to_disable = ['sync', 'import_file', 'import_folder', 'restore']
        self.app.start_long_operation(buttons_to_disable)
        threading.Thread(target=self.app.workers._sync_worker, args=(buttons_to_disable,), daemon=True).start()

    def show_version_history_ui(self):
        if not self.app.knowledge_base: return messagebox.showerror("系统错误", "知识库未初始化")
        history = self.app.knowledge_base.get_version_history()
        if not history: return messagebox.showinfo("无历史记录", "未能找到任何版本历史。")
        win = ttk.Toplevel(master=self.app.root, title="版本历史记录")
        tree = ttk.Treeview(win, columns=("Version", "Date", "Message"), show='headings')
        tree.heading("Version", text="版本"); tree.heading("Date", text="日期"); tree.heading("Message", text="提交信息")
        for item in history: tree.insert("", "end", values=(item['short_hash'], item['date'], item['message']), iid=item['hash'])
        tree.pack(fill='both', expand=True, padx=10, pady=10)
        def on_rollback():
            selected = tree.selection()
            if not selected: return messagebox.showwarning("未选择", "请选择一个要回退的版本。", parent=win)
            if messagebox.askyesno("确认回退", f"您确定要将手册回退到版本 {tree.item(selected[0], 'values')[0]} 吗？此操作不可撤销！", parent=win):
                win.destroy()
                threading.Thread(target=self.app.workers._rollback_worker, args=(selected[0],), daemon=True).start()
        ttk.Button(win, text="回退到选中版本", command=on_rollback, bootstyle="danger").pack(pady=10)

    def clear_chromadb_ui(self):
        if not self.app.knowledge_base: return messagebox.showerror("系统错误", "知识库未初始化")
        if messagebox.askyesno("⚠️ 确认清空", "【危险操作】确定要清空所有向量吗？此操作不可恢复！"):
            threading.Thread(target=self.app.knowledge_base.clear_vector_database, daemon=True).start()

    def clear_cache_ui(self):
        if not self.app.knowledge_base: return messagebox.showerror("系统错误", "知识库未初始化")
        if messagebox.askyesno("确认清除缓存", "确定要清除所有LLM调用缓存吗？"):
            threading.Thread(target=self.app.workers._clear_cache_worker, daemon=True).start()

    def restore_template_handbook_ui(self):
        if not self.app.knowledge_base: return messagebox.showerror("系统错误", "知识库未初始化")
        if messagebox.askyesno("🔥 确认恢复", "【危险操作】确定要将主手册恢复为初始模板？当前所有内容将被覆盖！"):
            threading.Thread(target=self.app.workers._restore_worker, daemon=True).start()

    def _restart_application(self):
        try:
            python = sys.executable
            script = os.path.abspath(sys.argv[0])
            if messagebox.askyesno("确认重启", f"将使用以下命令重启：\n\n{python} {script}\n\n确定吗？"):
                self.app.root.destroy()
                import subprocess
                subprocess.Popen([python, script], cwd=os.path.dirname(script))
                sys.exit(0)
        except Exception as e:
            messagebox.showerror("重启失败", f"无法重启应用程序:\n\n{e}")

    def submit_query_ui(self, event=None):
        query = self.app.query_entry.get().strip()
        if not query: return messagebox.showwarning("输入为空", "请输入您的问题。")
        self.app.answer_text.config(state='normal'); self.app.answer_text.delete("1.0", tk.END)
        self.app.answer_text.insert(tk.END, "正在思考中..."); self.app.answer_text.config(state='disabled')
        self.app.nav_buttons['submit_query'].config(state='disabled')
        threading.Thread(target=self.app.workers._query_worker, args=(query,), daemon=True).start()
    
    
    def on_llm_provider_change(self, event=None):
        if not self.app.knowledge_base: return
        new_provider = self.app.selected_llm.get()
        self.app.knowledge_base.set_llm_provider(new_provider)
        self.app.log_message_from_thread(f"LLM 服务商已切换为: {new_provider.upper()}", "INFO")

    # 以下是日志tab的辅助函数
    def show_log_context_menu(self, event):
        selection = self.app.log_tree.identify_row(event.y)
        if selection:
            self.app.log_tree.selection_set(selection)
            self.app.log_context_menu.post(event.x_root, event.y_root)

    def _copy_to_clipboard(self, text):
        self.app.root.clipboard_clear()
        self.app.root.clipboard_append(text)

    def copy_log_selection(self):
        selected = self.app.log_tree.selection()
        if not selected: return
        values = self.app.log_tree.item(selected[0])['values']
        self._copy_to_clipboard(f"[{values[0]}] [{values[1]}] {values[2]}")

    def copy_log_message_only(self):
        selected = self.app.log_tree.selection()
        if not selected: return
        self._copy_to_clipboard(str(self.app.log_tree.item(selected[0])['values'][2]))

    # 会话日志相关
    def refresh_log_sessions_list(self):
        if not self.app.knowledge_base: return
        for item in self.app.session_tree.get_children(): self.app.session_tree.delete(item)
        try:
            sessions = self.app.knowledge_base.list_log_sessions()
            self.app.session_tree.grid_forget(); self.app.session_vsb.grid_forget(); self.app.session_hsb.grid_forget(); self.app.empty_session_label.grid_forget()
            if not sessions:
                self.app.empty_session_label.grid(row=0, column=0, sticky='nsew')
            else:
                self.app.session_tree.grid(row=0, column=0, sticky='nsew'); self.app.session_vsb.grid(row=0, column=1, sticky='ns'); self.app.session_hsb.grid(row=1, column=0, sticky='ew')
                for session in sessions: self.app.session_tree.insert("", "end", iid=session['filename'], values=(session['timestamp'], session['source']))
        except Exception as e:
            self.app.log_message(f"刷新会话列表失败: {e}", "ERROR")

    def on_log_session_select(self, event=None):
        selected_items = self.app.session_tree.selection()
        if not selected_items:
            self.app.delete_session_btn.config(state="disabled")
            self.app.selected_count_label.config(text="")
            return

        count = len(selected_items)
        self.app.delete_session_btn.config(state="normal")
        if count == 1:
            self.app.selected_count_label.config(text="已选中 1 个")
            content = self.app.knowledge_base.get_log_content(selected_items[0])
            self.app.session_log_text.config(state='normal')
            self.app.session_log_text.delete("1.0", tk.END)
            self.app.session_log_text.insert(tk.END, content or f"无法加载日志: {selected_items[0]}")
            self.app.session_log_text.config(state='disabled')
        else:
            self.app.selected_count_label.config(text=f"已选中 {count} 个")
            self.app.session_log_text.config(state='normal')
            self.app.session_log_text.delete("1.0", tk.END)
            self.app.session_log_text.insert(tk.END, f"已选中 {count} 个会话，请点击“删除选中”进行批量删除。")
            self.app.session_log_text.config(state='disabled')

    def select_all_sessions(self):
        all_items = self.app.session_tree.get_children()
        if all_items:
            self.app.session_tree.selection_set(all_items)
            self.on_log_session_select()

    def delete_selected_sessions(self):
        selected_items = self.app.session_tree.selection()
        if not selected_items: return messagebox.showwarning("未选择", "请先选择要删除的会话。")
        count = len(selected_items)
        if not messagebox.askyesno(f"确认删除 {count} 个会话", f"确定要删除选中的 {count} 个会话吗？\n此操作不可恢复！", icon='warning'): return
        self.app.delete_session_btn.config(state="disabled")
        threading.Thread(target=self.app.workers._delete_sessions_worker, args=(list(selected_items),), daemon=True).start()

    # 预览TAB相关
    def load_full_content(self):
        # 简化版，具体分页逻辑可以按需移过来
        if hasattr(self.app, 'full_html_content') and self.app.full_html_content:
            self.app.preview_widget.set_html(self.app.full_html_content)
            self._hide_load_full_button()

    def _show_load_full_button(self):
        if hasattr(self.app, 'load_full_btn'):
            if hasattr(self.app, 'pagination_frame') and self.app.pagination_frame.winfo_ismapped(): self.app.pagination_frame.pack_forget()
            self.app.load_full_btn.pack(side=tk.LEFT, padx=5)

    def _hide_load_full_button(self):
        if hasattr(self.app, 'load_full_btn') and self.app.load_full_btn.winfo_ismapped(): self.app.load_full_btn.pack_forget()
        if hasattr(self.app, 'pagination_frame') and self.app.pagination_frame.winfo_ismapped(): self.app.pagination_frame.pack_forget()
        
    # 章节编辑相关
    def _load_structure_for_editing(self):
        if not self.app.knowledge_base: return
        for i in self.app.section_tree.get_children(): self.app.section_tree.delete(i)
        structure, lines = self.app.knowledge_base.get_document_structure_for_ui()
        if not structure: return
        self.app.editable_doc_structure = structure
        self.app.editable_doc_lines = lines
        node_map = {"": ""}
        for section in self.app.editable_doc_structure:
            parent_number = '.'.join(section.get('number', '').split('.')[:-1])
            parent_id = node_map.get(parent_number, "")
            node_id = self.app.section_tree.insert(parent_id, 'end', iid=section['number'], text=f"{section['number']} {section['title']}", open=section['level']<=2)
            node_map[section['number']] = node_id

    def _on_section_select_for_editing(self, event=None):
        selected = self.app.section_tree.selection()
        if not selected: return
        section_number = selected[0]
        section_info = next((s for s in self.app.editable_doc_structure if s.get('number') == section_number), None)
        if not section_info: return
        
        self.app.currently_editing_section = section_info
        content = self.app.knowledge_base.get_section_content_only_for_ui(section_number)
        
        self.app.section_editor.config(state="normal")
        self.app.section_editor.delete("1.0", tk.END)
        self.app.section_editor.insert("1.0", content or "")
        
        self.app.save_section_btn.config(state="normal")
        self.app.rename_section_btn.config(state="normal")
        self.app.delete_section_btn.config(state="normal")
        self.app.add_section_btn.config(state="normal")
        self.app.editing_status_label.config(text=f"正在编辑: {section_number} {section_info.get('title', '')}")

    def _save_edited_section_content(self):
        if not self.app.currently_editing_section: return
        section_number = self.app.currently_editing_section.get("number")
        new_content = self.app.section_editor.get("1.0", tk.END)
        
        self.app.save_section_btn.config(state="disabled")
        def worker():
            success = self.app.knowledge_base.replace_section_content_only_for_ui(section_number, new_content)
            def ui_update():
                self.app.save_section_btn.config(state="normal")
                if not success: messagebox.showerror("失败", f"保存章节 {section_number} 内容失败")
            self.app.root.after(0, ui_update)
        threading.Thread(target=worker, daemon=True).start()

    def _rename_selected_section(self):
        if not self.app.currently_editing_section: return
        current_title = self.app.currently_editing_section.get("title", "")
        section_number = self.app.currently_editing_section.get("number")
        
        dialog = ttk.dialogs.dialogs.QueryDialog(title="重命名", prompt="输入新标题:", initialvalue=current_title)
        dialog.show()
        new_title = dialog.result

        if new_title and new_title.strip() and new_title != current_title:
            threading.Thread(target=self.app.workers._rename_section_worker, args=(section_number, new_title.strip()), daemon=True).start()

    def _delete_selected_section(self):
        if not self.app.currently_editing_section: return
        section_number = self.app.currently_editing_section.get("number")
        if messagebox.askyesno("⚠️ 确认删除", f"确定要删除章节 '{section_number}' 及其所有子章节吗？\n此操作不可恢复！"):
            threading.Thread(target=self.app.workers._delete_section_worker, args=(section_number,), daemon=True).start()
    
    def _add_child_section(self):
        if not self.app.currently_editing_section: return
        parent_number = self.app.currently_editing_section.get("number")
        dialog = ttk.dialogs.dialogs.QueryDialog(title="添加子章节", prompt="输入新章节标题:")
        dialog.show()
        new_title = dialog.result
        if new_title and new_title.strip():
            threading.Thread(target=self.app.workers._add_section_worker, args=(parent_number, new_title.strip()), daemon=True).start()

    def _reorganize_numbering_ui(self):
        if not self.app.knowledge_base: return
        msg = "确定要自动重新整理整个文档的所有章节编号吗？\n此操作会增量同步数据库并创建版本记录。"
        if messagebox.askyesno("确认全局整理", msg, icon='warning'):
            threading.Thread(target=self.app.workers._reorganize_numbering_worker, daemon=True).start()

    def _show_outline_tree_dialog(self, title: str, data: dict):
        """
        【V2 - UI优化版】
        显示一个带滚动条的、更美观的树状大纲对话框。
        """
        win = ttk.Toplevel(master=self.app.root, title=title)
        win.geometry("600x700") # 给了更大的默认尺寸

        # 1. 创建一个主框架，提供边距
        main_frame = ttk.Frame(win, padding=10)
        main_frame.pack(fill=tk.BOTH, expand=True)

        # 2. 创建一个容器专门用来放Treeview和滚动条
        tree_container = ttk.Frame(main_frame)
        tree_container.pack(fill=tk.BOTH, expand=True)

        # 3. 创建滚动条
        tree_scrollbar = ttk.Scrollbar(tree_container, orient=tk.VERTICAL)
        tree_scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        # 4. 创建Treeview，并与滚动条绑定
        tree = ttk.Treeview(tree_container, bootstyle="primary", show="tree", yscrollcommand=tree_scrollbar.set)
        tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        
        # 5. 完成双向绑定
        tree_scrollbar.config(command=tree.yview)

        # 6. 填充数据 (这部分逻辑不变)
        def populate_tree(parent_id, node_data):
            for child in node_data.get("children", []):
                node_text = f"{child.get('number', '')} {child.get('title', '未知')}".strip()
                # 初始时只展开前两级
                is_open = len(child.get('number','').split('.')) <= 2
                child_id = tree.insert(parent_id, 'end', text=node_text, open=is_open)
                if child.get("children"):
                    populate_tree(child_id, child)
        
        # 假设根节点是 data 本身
        populate_tree("", data)
        
        ttk.Button(main_frame, text="❌ 关闭", command=win.destroy).pack(pady=(10, 0))

    def _section_sort_key(self, section_num_str: str) -> tuple:
        if not section_num_str or not isinstance(section_num_str, str): return (float('inf'),)
        try:
            return tuple(map(int, section_num_str.split('.')))
        except (ValueError, AttributeError):
            return (float('inf'),)
            
    def _show_database_validation_dialog(self, report):
        """
        【V2 - UI优化版】
        显示一个带滚动条和更清晰布局的数据库验证报告。
        """
        win = ttk.Toplevel(master=self.app.root, title="数据库完整性验证报告")
        win.geometry("900x600") # 给了更大的默认尺寸

        notebook = ttk.Notebook(win, padding=10)
        notebook.pack(fill=tk.BOTH, expand=True)
        
        # --- 概要 Tab (保持不变) ---
        summary_frame = ttk.Frame(notebook, padding=15)
        notebook.add(summary_frame, text="📊 概要")
        stats = report.get('statistics', {})
        summary_content = (
            f"文档中章节总数: {stats.get('total_sections_in_doc', 0)}\n"
            f"  - 父章节数: {stats.get('parent_sections_count', 0)}\n"
            f"  - 叶子章节数: {stats.get('leaf_sections_count', 0)}\n\n"
            f"向量数据库块总数: {stats.get('total_chunks', 0)}\n"
            f"已处理的章节数: {stats.get('processed_sections_count', 0)}\n\n"
            f"缺失内容的叶子章节数: {stats.get('missing_leaf_sections_count', 0)} (❗)\n"
            f"孤立的数据库块数: {stats.get('orphaned_chunks_count', 0)} (⚠️)"
        )
        ttk.Label(summary_frame, text=summary_content, justify=tk.LEFT, font=("-size 10")).pack(padx=10, pady=10, anchor='w')
        
        # --- 详情 Tab (进行UI优化) ---
        details_frame = ttk.Frame(notebook, padding=(10, 10, 10, 0))
        notebook.add(details_frame, text="📋 详情列表")
        
        # 1. 创建容器 Frame
        tree_container = ttk.Frame(details_frame)
        tree_container.pack(fill=tk.BOTH, expand=True)
        
        # 2. 创建滚动条
        tree_scrollbar = ttk.Scrollbar(tree_container, orient=tk.VERTICAL)
        tree_scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        # 3. 创建 Treeview 并绑定
        cols = ("章节号", "标题", "类型", "块数量", "状态")
        tree = ttk.Treeview(tree_container, columns=cols, show='headings', yscrollcommand=tree_scrollbar.set)
        
        # 4. 完成双向绑定
        tree_scrollbar.config(command=tree.yview)

        # 5. 设置表头和列宽 (优化美观度)
        for col in cols:
            tree.heading(col, text=col)
        tree.column("章节号", width=100, anchor='w', stretch=False)
        tree.column("标题", width=350, anchor='w')
        tree.column("类型", width=80, anchor='center', stretch=False)
        tree.column("块数量", width=80, anchor='center', stretch=False)
        tree.column("状态", width=80, anchor='center', stretch=False)

        tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        # 6. 填充数据 (逻辑不变)
        section_details = report.get('section_details', {})
        # 使用你已经写好的排序函数
        sorted_items = sorted(section_details.items(), key=lambda item: self._section_sort_key(item[0]))

        for num, info in sorted_items:
            is_leaf = info.get('is_leaf', False)
            chunk_count = info.get('chunk_count', 0)
            type_ = "🍃 叶子" if is_leaf else "📁 父"
            status = ("✅ 正常" if chunk_count > 0 else "❌ 缺失") if is_leaf else "✔️ 正常"
            tree.insert("", "end", values=(num, info.get('title', '未知'), type_, chunk_count, status))
    def open_test_case_editor(self):
        """
        打开Ragas测试用例编辑器。
        在打开前，会先尝试从 `ragas_test_set.json` 文件加载所有测试用例。
        """
        test_set_file = "ragas_test_set.json"
        
        if os.path.exists(test_set_file):
            try:
                with open(test_set_file, 'r', encoding='utf-8') as f:
                    content = f.read()
                    if content.strip():
                        self.app.ragas_test_set = json.loads(content)
                    else:
                        self.app.ragas_test_set = []
                self.app.log_message(f"已从 '{test_set_file}' 加载了 {len(self.app.ragas_test_set)} 个测试用例。", "INFO")
            except (json.JSONDecodeError, IOError) as e:
                self.app.ragas_test_set = []
                self.app.log_message(f"加载 '{test_set_file}' 失败: {e}。测试用例列表已清空。", "ERROR")
                self.app.show_message("showerror", "加载失败", f"无法加载测试用例文件:\n{e}")
        else:
            self.app.ragas_test_set = []
            self.app.log_message(f"'{test_set_file}' 不存在。将从一个空的测试集开始。", "INFO")
        
        # 【核心修改】调用新的函数来更新Treeview和标签
        self.update_ragas_case_list_and_count()

        editor = TestCaseEditor(self.app)
        editor.transient(self.app.root)
        editor.grab_set()
        self.app.root.wait_window(editor)

# 找到并替换 update_ragas_case_count
    def update_ragas_case_list_and_count(self):
        """更新Ragas UI，填充Treeview并显示测试用例数量"""
        # 清空现有的Treeview
        for item in self.app.ragas_case_tree.get_children():
            self.app.ragas_case_tree.delete(item)

        # 填充新的测试用例
        for i, case in enumerate(self.app.ragas_test_set):
            # 使用索引作为iid，方便后续根据selection获取原始数据
            self.app.ragas_case_tree.insert("", "end", iid=str(i), values=(case.get("question", "无问题"),))

        count = len(self.app.ragas_test_set)
        # 更新Labelframe的标题
        container_frame = self.app.ragas_case_tree.master.master
        container_frame.config(text=f"1. 评估测试集 (已加载 {count} 个，可多选)")

        if count > 0:
            self.app.nav_buttons['start_ragas'].config(state="normal")
        else:
            self.app.nav_buttons['start_ragas'].config(state="disabled")

# 找到并替换 start_ragas_evaluation
    def start_ragas_evaluation(self):
        """启动Ragas评估后台任务（仅评估选中项）。"""
        selected_iids = self.app.ragas_case_tree.selection()

        if not selected_iids:
            return self.app.show_message("showwarning", "未选择用例", "请在左侧列表中至少选择一个测试用例。")
        
        # 根据选中的iid从完整测试集中构建要评估的子集
        try:
            selected_cases = [self.app.ragas_test_set[int(iid)] for iid in selected_iids]
        except (IndexError, ValueError) as e:
            self.app.log_message(f"构建选中测试用例列表时出错: {e}", "ERROR")
            return self.app.show_message("showerror", "选择错误", "无法根据您的选择构建测试列表，请尝试刷新。")

        self.app.log_message(f"开始对 {len(selected_cases)} 个选中的用例执行 Ragas 评估...", "INFO")
        buttons_to_disable = ['start_ragas', 'edit_cases_btn', 'generate_cases_btn']
        self.app.start_long_operation(buttons_to_disable)
        
        # 将选中的用例作为参数传递给后台工作线程
        threading.Thread(
            target=self.app.workers._ragas_evaluation_worker, 
            args=(selected_cases,), 
            daemon=True
        ).start()

# 在文件末尾（或EventHandlers类的末尾）添加这两个新函数
    def select_all_cases(self):
        """全选Ragas测试用例列表中的所有项。"""
        all_items = self.app.ragas_case_tree.get_children()
        self.app.ragas_case_tree.selection_set(all_items)

    def deselect_all_cases(self):
        """全不选Ragas测试用例列表中的所有项。"""
        self.app.ragas_case_tree.selection_set()
    def _render_and_display_page(self, page_num):
        """
        一个快速的辅助函数，用于渲染并显示指定页面的内容。
        这个函数在UI主线程中被调用，必须非常快。
        """
        try:
            from markdown_it import MarkdownIt
            from mdit_py_plugins.container import container_plugin
            from mdit_py_plugins.admon import admon_plugin
            CONTAINER_PLUGIN_AVAILABLE = True
            ADMON_PLUGIN_AVAILABLE = True
        except ImportError:
            MarkdownIt = None

        try:
            # 获取指定页的Markdown内容
            markdown_page_content = self.app.markdown_pages[page_num]

            # 渲染这一页的HTML
            if MarkdownIt:
                md = MarkdownIt("default", {"html": True})
                if CONTAINER_PLUGIN_AVAILABLE:
                    for type_ in ['tip', 'warning', 'danger', 'info', 'note']: md.use(container_plugin, type_)
                elif ADMON_PLUGIN_AVAILABLE:
                    md.use(admon_plugin)
                html_content = md.render(markdown_page_content)
            else:
                html_content = f"<pre>{html.escape(markdown_page_content)}</pre>"
            
            # 更新UI组件
            self.app.preview_widget.set_html(html_content)
            self.app.content_info_label.config(text=f"第 {page_num + 1} / {self.app.total_pages} 页")
            
            # 更新按钮状态
            self.app.nav_buttons['prev_page'].config(state="normal" if page_num > 0 else "disabled")
            self.app.nav_buttons['next_page'].config(state="normal" if page_num < self.app.total_pages - 1 else "disabled")

        except Exception as e:
            import html
            import traceback
            error_html = f"<h1>❌ 渲染页面失败</h1><p>{html.escape(str(e))}</p><pre>{html.escape(traceback.format_exc())}</pre>"
            self.app.preview_widget.set_html(error_html)
    def search_handbook_content(self, event=None):
        """
        【【【新增功能 - 全局内容搜索】】】
        在整个手册的原始内容中查找，并自动定位到章节。
        """
        if not self.app.editable_doc_lines:
            self.app.show_message("showwarning", "未加载", "请先点击 🔄 加载/刷新目录。")
            return

        term = self.app.global_search_entry.get().strip()
        if not term: return

        # 检查搜索词是否改变，如果改变了，重置搜索起始位置
        if not hasattr(self, '_last_global_search_term') or self._last_global_search_term != term:
            self._last_global_search_term = term
            self._last_global_search_pos = (0, 0) # (line_index, char_index)
        
        start_line, start_char = self._last_global_search_pos
        lines = self.app.editable_doc_lines
        
        # 从上一次的位置开始，遍历整个文档（支持循环）
        for i in range(len(lines)):
            current_line_idx = (start_line + i) % len(lines)
            line_content = lines[current_line_idx]
            
            # 确定在当前行内的搜索起始点
            search_from_char = start_char if i == 0 else 0
            
            pos = line_content.lower().find(term.lower(), search_from_char)

            if pos != -1:
                # 找到了！
                found_section = self._find_section_for_line(current_line_idx)
                if found_section:
                    section_number = found_section['number']
                    
                    # 更新下一次搜索的起始位置
                    self._last_global_search_pos = (current_line_idx, pos + 1)

                    # 在UI中选中并显示章节
                    self.app.section_tree.selection_set(section_number)
                    self.app.section_tree.see(section_number)
                    
                    # 展开父节点
                    parent = self.app.section_tree.parent(section_number)
                    while parent:
                        self.app.section_tree.item(parent, open=True)
                        parent = self.app.section_tree.parent(parent)

                    # 手动触发选中事件来加载内容，然后高亮
                    self.app.section_tree.event_generate("<<TreeviewSelect>>")
                    self.app.root.after(50, lambda: self._highlight_in_editor(term)) # 延迟执行高亮

                    return # 结束本次查找

            # 如果当前行没找到，下一行的搜索将从头开始
            start_char = 0 
            
        # 如果遍历完整个文档都没找到
        self.app.show_message("showinfo", "查找完成", f"在整个手册中未找到 '{term}'。")
        self._last_global_search_pos = (0, 0) # 重置搜索位置

    def _find_section_for_line(self, line_index):
        """辅助函数：根据行号找到其所属的章节信息。"""
        for section in reversed(self.app.editable_doc_structure):
            if section['start_line'] <= line_index:
                return section
        return None

    def _highlight_in_editor(self, term):
        """辅助函数：在右侧编辑器中高亮显示所有匹配的关键词。"""
        editor = self.app.section_editor
        editor.tag_remove('found', '1.0', tk.END)
        if not term: return

        start_pos = '1.0'
        while True:
            start_pos = editor.search(term, start_pos, stopindex=tk.END, nocase=True)
            if not start_pos:
                break
            end_pos = f"{start_pos}+{len(term)}c"
            editor.tag_add('found', start_pos, end_pos)
            start_pos = end_pos
        
        editor.tag_config('found', background='skyblue', foreground='white')
    def _get_all_tree_items(self):
        """
        一个辅助函数，用于按顺序获取Treeview中的所有item ID。
        """
        items = []
        def _traverse(parent):
            for child in self.app.section_tree.get_children(parent):
                items.append(child)
                _traverse(child)
        _traverse("") # 从根节点开始遍历
        return items
    def generate_test_cases_ui(self):
        """
        响应UI事件，启动测试用例自动生成流程。
        """
        if not self.app.knowledge_base: return
        
        # 1. 让用户选择源文档
        doc_path = filedialog.askopenfilename(
            title="选择一个源文档来生成测试用例",
            filetypes=[("支持的文档", "*.txt *.md *.pdf"), ("所有文件", "*.*")]
        )
        if not doc_path:
            return

        # 2. 弹窗询问要生成的数量
        num_cases = simpledialog.askinteger(
            "生成数量", 
            "您希望生成多少个测试用例？",
            parent=self.app.root,
            minvalue=1,
            maxvalue=50,
            initialvalue=10
        )
        if not num_cases:
            return

        # 3. 禁用相关按钮，启动后台工作线程
        buttons_to_disable = ['generate_cases_btn', 'edit_cases_btn', 'start_ragas']
        self.app.start_long_operation(buttons_to_disable)
        
        threading.Thread(
            target=self.app.workers._generate_test_cases_worker, 
            args=(doc_path, num_cases), 
            daemon=True
        ).start()   
