# main.py
import tkinter as tk
import ttkbootstrap as ttk
import sys
import traceback
from tkinter import messagebox
import os
from ui.app import KnowledgeBaseUI

class CustomTheme:
    @staticmethod
    def create():
        try:
            import ttkbootstrap as ttk
            return "sandstone"
        except Exception as e:
            print(f"ttkbootstrap库似乎有问题: {e}。将使用默认tkinter主题。")
            return "default"

if __name__ == "__main__":
    try:
        print("🚀 启动程序...")
        PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), os.pardir))
        print(f"📂 项目根目录已设定为: {PROJECT_ROOT}")        
        theme_name = CustomTheme.create()
        print(f"🎨 主题设置: {theme_name}")
        
        if theme_name != "default":
            root = ttk.Window(themename=theme_name)
        else:
            root = tk.Tk()

        print("🏗️ 初始化 UI...")
        
        try:
            app = KnowledgeBaseUI(root, project_root=PROJECT_ROOT)
            print("✅ UI初始化成功")
        except Exception as e:
            print(f"❌ UI初始化失败: {e}")
            traceback.print_exc()
            messagebox.showerror("UI初始化失败", f"UI初始化时发生错误:\n\n{e}")
            sys.exit(1)
        
        print("▶️ 启动主循环...")
        try:
            root.mainloop()
        except Exception as e:
            print(f"❌ 主循环异常: {e}")
            traceback.print_exc()
        
        print("✅ 程序正常退出")
        
    except Exception as e:
        print(f"❌ 程序启动失败: {e}")
        traceback.print_exc()
        try:
            messagebox.showerror("启动失败", f"程序启动时发生严重错误:\n\n{e}")
        except tk.TclError:
            input(f"程序启动时发生严重错误: {e}\n按任意键退出...")