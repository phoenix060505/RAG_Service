import tkinter as tk
from tkinter import messagebox, scrolledtext
import ttkbootstrap as ttk
from ttkbootstrap.constants import *
import threading
import queue
import sys
import traceback
from datetime import datetime
import os
# 导入拆分后的模块
from ui.utils.helpers import load_icons, KnowledgeBaseError
from ui.components import left_nav, progress_bar
from ui.tabs import qa_tab, log_tab, session_log_tab, editor_tab, ragas_tab
from ui.handlers.event_handlers import EventHandlers
from ui.handlers.background_workers import BackgroundWorkers
import pandas as pd

try:
    from tkhtmlview import HTMLLabel
except ImportError as e:
    traceback.print_exc()
    messagebox.showerror("依赖缺失", f"关键库导入失败！\n\n请检查控制台输出。\n\n原始错误: {e}")
    HTMLLabel = None

class KnowledgeBaseUI:
    def __init__(self, root, project_root):
        self.root = root
        self.root.title("TownAI")
        self.root.geometry("1500x900")
        self.root.protocol("WM_DELETE_WINDOW", self._on_window_closing)
        self.root.report_callback_exception = self.show_error
        self.project_root = project_root
        self.app_path = os.path.join(project_root, 'RAG_Service')
        # --- 状态和数据 ---
        self.knowledge_base = None
        self.message_queue = queue.Queue()
        self.file_queue = []
        self.icons = {}
        self.nav_buttons = {}
        self.selected_llm = tk.StringVar(value="gemini")
        self.is_worker_running = False
        self.is_processing_paused = False
        self.level_colors = {"INFO": "dark", "DEBUG": "secondary", "WARNING": "warning", "ERROR": "danger", "SUCCESS": "success"}
        self.ragas_test_set = []
        # --- 锁 ---
        self.backend_lock = threading.Lock()
        self.queue_lock = threading.Lock()
        
        # --- 实例化处理器 ---
        self.event_handlers = EventHandlers(self)
        self.workers = BackgroundWorkers(self)

        # --- 初始化UI ---
        load_icons(self)
        self.create_widgets()

        # 启动后台初始化
        threading.Thread(target=self.workers._initialize_backend_worker, daemon=True).start()
        self.update_ui_messages()

    def _on_window_closing(self):
        self.event_handlers._on_window_closing()
        
    def create_widgets(self):
        paned_window = ttk.PanedWindow(self.root, orient=HORIZONTAL)
        paned_window.pack(fill=BOTH, expand=True, padx=5, pady=5)

        nav_frame = ttk.Frame(paned_window)
        content_frame = ttk.Frame(paned_window, padding=10)

        paned_window.add(nav_frame, weight=0)
        paned_window.add(content_frame, weight=1)
        self.root.after(10, lambda: paned_window.sashpos(0, 220))

        # --- 使用导入的模块创建UI ---
        left_nav.create_left_nav(self, nav_frame)
        self.create_right_content(content_frame)

        # 禁用所有按钮直到后端准备好
        for key, btn in self.nav_buttons.items():
            btn.config(state="disabled")

    def create_right_content(self, parent):
        notebook = ttk.Notebook(parent, bootstyle="primary")
        notebook.pack(fill=BOTH, expand=True)
        
        qa_tab.create_qa_tab(self, notebook)
        editor_tab.create_section_editor_tab(self, notebook)
        ragas_tab.create_ragas_tab(self, notebook) 
        log_tab.create_log_tab(self, notebook)
        session_log_tab.create_session_log_tab(self, notebook)
        
        progress_bar.create_progress_bar(self, parent)

    def update_ui_messages(self):
        """处理来自后台线程的消息队列"""
        try:
            while not self.message_queue.empty():
                msg_type, content = self.message_queue.get_nowait()
                
                if msg_type == "backend_ready":
                    self._handle_backend_ready(content)
                elif msg_type == "backend_failed":
                    self._handle_backend_failed(content)
                elif msg_type == "log":
                    self.log_message(content[1], content[0])
                elif msg_type == "refresh_sessions":
                    self.event_handlers.refresh_log_sessions_list()
                    self.session_log_text.config(state='normal'); self.session_log_text.delete("1.0", tk.END); self.session_log_text.config(state='disabled')
                    self.delete_session_btn.config(state="disabled")
                elif msg_type == "display_answer":
                    self.answer_text.config(state='normal'); self.answer_text.delete("1.0", tk.END); self.answer_text.insert(tk.END, content); self.answer_text.config(state='disabled')
                elif msg_type == "progress":
                    self.update_progress_bar(content[0], content[1])
                elif msg_type == "end_operation":
                    self.end_long_operation(content)
                elif msg_type == "file_processed":
                    self.event_handlers._update_queue_status()
                elif msg_type == "ragas_result_ready":
                    self._handle_ragas_result(content)
                elif msg_type == "test_cases_generated": 
                    df = content
                    new_cases = df.to_dict('records')
                    self.ragas_test_set.extend(new_cases)
                    self.event_handlers.update_ragas_case_count()
                    self.show_message("showinfo", "生成成功", f"已成功生成并追加 {len(new_cases)} 个测试用例。")

    
        except queue.Empty:
            pass
        finally:
            if self.root and self.root.winfo_exists():
                self.root.after(100, self.update_ui_messages)

    def _handle_backend_ready(self, integrator):
        self.knowledge_base = integrator
        self.knowledge_base.set_log_callback(self.log_message_from_thread)
        self.knowledge_base.progress_callback = self.update_progress_from_thread
        self.selected_llm.set(getattr(self.knowledge_base, 'llm_provider', 'gemini'))
        
        for btn in self.nav_buttons.values():
            btn.config(state="normal")
        
        self._setup_llm_controls()
        self.event_handlers.refresh_log_sessions_list()
        self.parallel_processing_var.set(self.knowledge_base.processing_mode == 'parallel')
        self.root.title("TownAI") 
        self.log_message("✅ 后端系统初始化完成，UI已激活。", "SUCCESS")

    def _handle_backend_failed(self, error_message):
        self.log_message(error_message, "ERROR")
        messagebox.showerror("严重错误", error_message)
        self.root.title("RAG - 初始化失败")

    def log_message_from_thread(self, message, level="INFO"):
        self.message_queue.put(("log", (level, message)))

    def log_message(self, message, level="INFO"):
        if hasattr(self, 'log_tree') and self.log_tree.winfo_exists():
            timestamp = datetime.now().strftime("%H:%M:%S")
            try:
                self.log_tree.insert("", 'end', values=(timestamp, level, message), tags=(level,))
                self.log_tree.yview_moveto(1)
            except tk.TclError:
                pass


    def start_long_operation(self, button_keys_to_disable, is_determinate=False):
        self.progress_bar.config(mode='determinate' if is_determinate else 'indeterminate', value=0)
        if not is_determinate: self.progress_bar.start(10)
        self.progress_container.pack(side=BOTTOM, fill=X, padx=10, pady=(5,5))
        for key in button_keys_to_disable:
            if key in self.nav_buttons: self.nav_buttons[key].config(state="disabled")

    def end_long_operation(self, button_keys_to_enable):
        self.progress_bar.stop()
        self.progress_container.pack_forget()
        for key in button_keys_to_enable:
            if key in self.nav_buttons: self.nav_buttons[key].config(state="normal")

    def update_progress_bar(self, current, total):
        if self.progress_bar.winfo_exists():
            if self.progress_bar['mode'] != 'determinate': self.progress_bar.config(mode='determinate')
            self.progress_bar['maximum'] = total
            self.progress_bar['value'] = current
            self.root.update_idletasks()
            
    def _setup_llm_controls(self):
        """
        设置LLM提供商选择控件。
        此版本会动态地从配置中读取所有可用的LLM提供商并填充到下拉列表中。
        """
        if not hasattr(self.knowledge_base, 'llm_configs') or not self.knowledge_base.llm_configs:
            self.app.log_message_from_thread("无法设置LLM控件，因为后端配置尚未加载。", "WARNING")
            return

        if hasattr(self, 'llm_init_label') and self.llm_init_label.winfo_exists():
            self.llm_init_label.destroy()

        llm_control_frame = self.nav_buttons['test_llm'].master

        providers = list(self.knowledge_base.llm_configs.keys())
        
        if hasattr(self, 'llm_selector') and self.llm_selector.winfo_exists():
            self.llm_selector['values'] = providers
        else:
            self.llm_selector = ttk.Combobox(
                llm_control_frame, 
                textvariable=self.selected_llm, 
                values=providers, 
                state="readonly", 
                font=("-size 9")
            )
            self.llm_selector.pack(fill=X, pady=(0, 5), before=self.nav_buttons.get('test_llm'))
            self.llm_selector.bind("<<ComboboxSelected>>", self.event_handlers.on_llm_provider_change)
        
        if self.selected_llm.get() not in providers:
            self.selected_llm.set(providers[0] if providers else "")
    def show_error(self, exc_type, exc_value, exc_traceback):
        error_message = "".join(traceback.format_exception(exc_type, exc_value, exc_traceback))
        print("捕获到未处理的UI异常:", file=sys.stderr)
        print(error_message, file=sys.stderr)
        sys.stderr.flush()
        messagebox.showerror("程序遇到错误 (UI Thread)", f"UI线程发生了一个未处理的异常。\n\n摘要: {exc_value}\n\n详细信息已打印到控制台。")

    def show_message(self, msg_type, title, message):
        """统一的消息弹窗接口"""
        if msg_type == "showinfo":
            messagebox.showinfo(title, message)
        elif msg_type == "showerror":
            messagebox.showerror(title, message)
        elif msg_type == "showwarning":
            messagebox.showwarning(title, message)
    def update_progress_from_thread(self, current_step, total_steps):
        """
        这个方法由后台线程调用，用于安全地将进度更新信息放入队列。
        它是后端和前端UI之间的桥梁。
        """
        self.message_queue.put(("progress", (current_step, total_steps)))            
    def _handle_ragas_result(self, result_df):
        """在UI上显示Ragas评估结果"""
        # 1. 清空旧数据
        for item in self.ragas_results_tree.get_children():
            self.ragas_results_tree.delete(item)
        
        self.ragas_summary_text.config(state='normal')
        self.ragas_summary_text.delete("1.0", tk.END)

        # 【核心修改点 A：在填充表格时，增加获取新指标值的代码】
        # 2. 填充新数据
        for index, row in result_df.iterrows():
            self.ragas_results_tree.insert("", "end", values=(
                row.get('question', 'N/A'),
                f"{row.get('faithfulness', 0):.3f}",
                f"{row.get('answer_relevancy', 0):.3f}",
                f"{row.get('context_recall', 0):.3f}",
                f"{row.get('context_precision', 0):.3f}",
                f"{row.get('context_relevancy', 0):.3f}",  # <-- 新增
                f"{row.get('answer_correctness', 0):.3f}"   # <-- 新增
            ))
        
        # 【核心修改点 B：在生成摘要时，增加对新指标的计算和显示】
        # 3. 生成并显示摘要
        # 使用.get(key, pd.Series(dtype='float64')) 来安全地处理可能不存在的列
        summary = (
            f"评估完成！\n"
            f"  - 平均忠实度 (Faithfulness): {result_df.get('faithfulness', pd.Series(dtype='float64')).mean():.3f}\n"
            f"  - 平均答案相关性 (Answer Relevancy): {result_df.get('answer_relevancy', pd.Series(dtype='float64')).mean():.3f}\n"
            f"  - 平均上下文召回 (Context Recall): {result_df.get('context_recall', pd.Series(dtype='float64')).mean():.3f}\n"
            f"  - 平均上下文精确 (Context Precision): {result_df.get('context_precision', pd.Series(dtype='float64')).mean():.3f}\n"
            f"  - 平均上下文相关 (Context Relevancy): {result_df.get('context_relevancy', pd.Series(dtype='float64')).mean():.3f}\n"  # <-- 新增
            f"  - 平均答案正确性 (Answer Correctness): {result_df.get('answer_correctness', pd.Series(dtype='float64')).mean():.3f}" # <-- 新增
        )
        self.ragas_summary_text.insert("1.0", summary)
        self.ragas_summary_text.config(state='disabled')
        self.log_message("RAGs 评估完成，结果已显示。", "SUCCESS")        