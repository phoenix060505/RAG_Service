# ui/components/test_case_editor.py
import tkinter as tk
import ttkbootstrap as ttk
from ttkbootstrap.constants import *
import json
import os
from tkinter import messagebox 
class TestCaseEditor(ttk.Toplevel):
    def __init__(self, parent_app):
        super().__init__(title="Ragas 测试用例编辑器", master=parent_app.root)
        self.app = parent_app
        self.test_set_path = os.path.join(self.app.project_root, "ragas_test_set.json")
        self.geometry("1000x700")

        self.create_widgets()
        self.load_test_cases()

    def create_widgets(self):
        main_frame = ttk.Frame(self, padding=10)
        main_frame.pack(fill=BOTH, expand=True)
        main_frame.rowconfigure(0, weight=1)
        main_frame.columnconfigure(0, weight=1)
        main_frame.columnconfigure(1, weight=2)

        # Left: List of test cases
        list_frame = ttk.Labelframe(main_frame, text="测试用例列表", padding=5)
        list_frame.grid(row=0, column=0, sticky="nsew", padx=(0, 5))
        self.listbox = tk.Listbox(list_frame, selectmode=tk.SINGLE)
        self.listbox.pack(fill=BOTH, expand=True)
        self.listbox.bind("<<ListboxSelect>>", self.on_select)
        
        # Right: Editor
        editor_frame = ttk.Labelframe(main_frame, text="编辑区", padding=10)
        editor_frame.grid(row=0, column=1, sticky="nsew", padx=(5, 0))
        editor_frame.columnconfigure(1, weight=1)

        ttk.Label(editor_frame, text="问题 (Question):").grid(row=0, column=0, sticky="w", pady=2)
        self.question_entry = ttk.Entry(editor_frame, font=("", 10))
        self.question_entry.grid(row=0, column=1, sticky="ew", pady=2)

        ttk.Label(editor_frame, text="标准答案 (Ground Truth):").grid(row=1, column=0, sticky="w", pady=2)
        self.ground_truth_text = tk.Text(editor_frame, height=10, wrap='word', font=("", 10))
        self.ground_truth_text.grid(row=1, column=1, sticky="nsew", pady=2)
        editor_frame.rowconfigure(1, weight=1)

        # Buttons
        button_frame = ttk.Frame(editor_frame)
        button_frame.grid(row=2, column=1, sticky="e", pady=10)
        ttk.Button(button_frame, text="新增", command=self.add_case).pack(side=LEFT, padx=5)
        ttk.Button(button_frame, text="更新选中", command=self.update_case).pack(side=LEFT, padx=5)
        ttk.Button(button_frame, text="删除选中", command=self.delete_case, bootstyle="danger").pack(side=LEFT, padx=5)
        ttk.Button(button_frame, text="清空表单", command=self.clear_form).pack(side=LEFT)

        # Bottom save/close button
        bottom_frame = ttk.Frame(self, padding=10)
        bottom_frame.pack(fill=X)
        ttk.Button(bottom_frame, text="💾 保存并关闭", command=self.save_and_close, bootstyle="success").pack()

    def on_select(self, event=None):
        selection = self.listbox.curselection()
        if not selection: return
        
        index = selection[0]
        case = self.app.ragas_test_set[index]
        self.question_entry.delete(0, tk.END)
        self.question_entry.insert(0, case["question"])
        self.ground_truth_text.delete("1.0", tk.END)
        self.ground_truth_text.insert("1.0", case["ground_truth"])

    def load_test_cases(self):
        self.listbox.delete(0, tk.END)
        if os.path.exists(self.test_set_path):
            try:
                with open(self.test_set_path, 'r', encoding='utf-8') as f:
                    self.app.ragas_test_set = json.load(f)
            except (json.JSONDecodeError, TypeError):
                self.app.ragas_test_set = []
        else:
             self.app.ragas_test_set = []
        
        for case in self.app.ragas_test_set:
            self.listbox.insert(tk.END, case["question"])
            self.app.event_handlers.update_ragas_case_list_and_count()

    def refresh_listbox(self):
        self.listbox.delete(0, tk.END)
        for case in self.app.ragas_test_set:
            self.listbox.insert(tk.END, case["question"])
        self.clear_form()

    def add_case(self):
        q = self.question_entry.get().strip()
        gt = self.ground_truth_text.get("1.0", tk.END).strip()
        if not q or not gt: return
        self.app.ragas_test_set.append({"question": q, "ground_truth": gt})
        self.refresh_listbox()

    def update_case(self):
        selection = self.listbox.curselection()
        if not selection: return
        index = selection[0]
        q = self.question_entry.get().strip()
        gt = self.ground_truth_text.get("1.0", tk.END).strip()
        if not q or not gt: return
        self.app.ragas_test_set[index] = {"question": q, "ground_truth": gt}
        self.refresh_listbox()

    def delete_case(self):
        selection = self.listbox.curselection()
        if not selection: return
        index = selection[0]
        del self.app.ragas_test_set[index]
        self.refresh_listbox()

    def clear_form(self):
        self.question_entry.delete(0, tk.END)
        self.ground_truth_text.delete("1.0", tk.END)
        self.listbox.selection_clear(0, tk.END)

    def save_and_close(self):
        try:
            with open(self.test_set_path, 'w', encoding='utf-8') as f:
                json.dump(self.app.ragas_test_set, f, ensure_ascii=False, indent=2)
            self.app.event_handlers.update_ragas_case_list_and_count()
            self.destroy()
        except Exception as e:
            messagebox.showerror("保存失败", f"无法保存测试用例文件: {e}", parent=self)