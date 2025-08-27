# ui/tabs/qa_tab.py
from tkinter import scrolledtext
import ttkbootstrap as ttk
from ttkbootstrap.constants import *
from ui.utils.helpers import Tooltip

def create_qa_tab(app, notebook):
    qa_frame = ttk.Frame(notebook, padding=(10, 10, 10, 0))
    notebook.add(qa_frame, text="❓ 问答查询")

    app.answer_text = scrolledtext.ScrolledText(qa_frame, wrap='word', font=("微软雅黑", 11), relief="flat", padx=10, pady=10)
    app.answer_text.pack(fill=BOTH, expand=True)
    app.answer_text.config(state='disabled')

    input_container = ttk.Frame(qa_frame, padding=(10, 15))
    input_container.pack(fill=X, side=BOTTOM)
    
    input_container.columnconfigure(0, weight=1)

    app.query_entry = ttk.Entry(input_container, font=("微软雅黑", 12))
    app.query_entry.grid(row=0, column=0, sticky='ew', ipady=5)
    app.query_entry.bind("<Return>", app.event_handlers.submit_query_ui)
    
    submit_button = ttk.Button(input_container, text="➤", command=app.event_handlers.submit_query_ui, bootstyle="primary")
    submit_button.grid(row=0, column=1, sticky='ns', padx=(10, 0))
    app.nav_buttons['submit_query'] = submit_button
    Tooltip(submit_button, "发送问题")