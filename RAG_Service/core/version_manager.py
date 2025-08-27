# src/version_manager.py (v1.1)

import git
import os
from datetime import datetime

class VersionManager:
    """
    使用 GitPython 管理主文档的版本控制。
    """
    def __init__(self, repo_path: str, file_to_track: str, log_callback=print):
        self.repo_path = repo_path
        self.file_path = os.path.join(repo_path, file_to_track)
        self.file_to_track = file_to_track
        self.log_callback = log_callback
        self.repo = self._setup_repository()

    def _setup_repository(self):
        """初始化Git仓库，如果不存在的话。"""
        try:
            if not os.path.exists(self.repo_path):
                os.makedirs(self.repo_path)
            
            if not os.path.exists(os.path.join(self.repo_path, '.git')):
                # 新建仓库
                repo = git.Repo.init(self.repo_path)
                self.log_callback("✅ 在手册目录中成功初始化Git仓库。", "SUCCESS")
                
                # 创建 .gitignore 文件
                gitignore_path = os.path.join(self.repo_path, '.gitignore')
                with open(gitignore_path, 'w', encoding='utf-8') as f:
                    f.write("chroma_db/\n")
                    f.write("*.pyc\n")
                    f.write("__pycache__/\n")
                    f.write("handbook_outline.json\n")  # 添加大纲文件到忽略列表
                
                repo.index.add(['.gitignore'])
                repo.index.commit("Initial commit: Add .gitignore")
                return repo
            else:
                # 仓库已存在，检查是否有提交
                repo = git.Repo(self.repo_path)
                
                # 检查是否有任何提交
                try:
                    # 尝试获取HEAD
                    _ = repo.head.commit
                except ValueError:
                    # 没有提交，创建初始提交
                    self.log_callback("⚠️ 检测到空仓库，创建初始提交...", "WARNING")
                    
                    # 确保 .gitignore 存在
                    gitignore_path = os.path.join(self.repo_path, '.gitignore')
                    if not os.path.exists(gitignore_path):
                        with open(gitignore_path, 'w', encoding='utf-8') as f:
                            f.write("chroma_db/\n")
                            f.write("*.pyc\n")
                            f.write("__pycache__/\n")
                            f.write("handbook_outline.json\n")
                    
                    # 如果主文档存在，添加它
                    if os.path.exists(self.file_path):
                        repo.index.add([self.file_to_track, '.gitignore'])
                        repo.index.commit("Initial commit: Add handbook and .gitignore")
                    else:
                        # 创建 README 作为初始文件
                        readme_path = os.path.join(self.repo_path, 'README.md')
                        with open(readme_path, 'w', encoding='utf-8') as f:
                            f.write("# 南科手册plus\n\n由AI自动维护的知识库。\n")
                        
                        repo.index.add(['.gitignore', 'README.md'])
                        repo.index.commit("Initial commit: Add .gitignore and README")
                    
                    self.log_callback("✅ 成功创建初始提交", "SUCCESS")
                
                return repo
                
        except Exception as e:
            self.log_callback(f"❌ 初始化Git仓库失败: {e}", "ERROR")
            self.log_callback("   请确保您的系统已安装Git，并且程序有权限访问该目录。", "WARNING")
            return None

    def commit_changes(self, message: str) -> bool:
        """创建一个新的提交来记录文件的变更。"""
        if not self.repo:
            self.log_callback("⚠️ Git仓库未初始化，跳过提交。", "WARNING")
            return False
        try:
            if not os.path.exists(self.file_path):
                self.log_callback(f"⚠️ 文件 {self.file_to_track} 不存在，无法提交。", "WARNING")
                return False

            # 检查文件是否有实际变动
            if not self.repo.is_dirty(path=self.file_to_track):
                self.log_callback("ℹ️ 文件无变动，无需创建新版本。", "DEBUG")
                return True

            self.repo.index.add([self.file_to_track])
            commit = self.repo.index.commit(message)
            self.log_callback(f"✅ 已创建新版本: {commit.hexsha[:7]} - {message}", "SUCCESS")
            return True
        except Exception as e:
            self.log_callback(f"❌ 创建版本提交时出错: {e}", "ERROR")
            return False

    def get_version_history(self, limit: int = 50) -> list:
        """获取文件的版本历史记录。"""
        if not self.repo:
            return []
        try:
            # 确保有提交历史
            try:
                _ = self.repo.head.commit
            except ValueError:
                self.log_callback("⚠️ 仓库没有提交历史", "WARNING")
                return []
            
            commits = list(self.repo.iter_commits(paths=self.file_to_track, max_count=limit))
            history = []
            for commit in commits:
                history.append({
                    'hash': commit.hexsha,
                    'short_hash': commit.hexsha[:7],
                    'message': commit.message.strip(),
                    'author': commit.author.name,
                    'date': commit.committed_datetime.strftime('%Y-%m-%d %H:%M:%S')
                })
            return history
        except Exception as e:
            self.log_callback(f"❌ 获取版本历史时出错: {e}", "ERROR")
            return []

    def rollback_to_version(self, commit_hash: str) -> bool:
        """将文件回退到指定的版本。"""
        if not self.repo:
            self.log_callback("⚠️ Git仓库未初始化，无法回退。", "WARNING")
            return False
        try:
            # 检查提交是否存在
            try:
                commit = self.repo.commit(commit_hash)
            except git.BadName:
                self.log_callback(f"❌ 无效的提交哈希: {commit_hash[:7]}", "ERROR")
                return False
            
            # 检查文件在该提交中是否存在
            try:
                self.repo.git.checkout(commit_hash, '--', self.file_to_track)
                self.log_callback(f"✅ 文件已成功回退到版本: {commit_hash[:7]}", "SUCCESS")
                
                # 自动提交回退操作
                if self.repo.is_dirty(path=self.file_to_track):
                    self.repo.index.add([self.file_to_track])
                    self.repo.index.commit(f"Rollback to version {commit_hash[:7]}")
                    self.log_callback("✅ 已创建回退操作的新提交", "SUCCESS")
                
                return True
            except git.GitCommandError as e:
                if "pathspec" in str(e):
                    self.log_callback(f"❌ 文件 {self.file_to_track} 在版本 {commit_hash[:7]} 中不存在", "ERROR")
                else:
                    self.log_callback(f"❌ 回退失败: {e}", "ERROR")
                return False
                
        except Exception as e:
            self.log_callback(f"❌ 回退到版本 {commit_hash[:7]} 时出错: {e}", "ERROR")
            return False

    def get_current_branch(self) -> str:
        """获取当前分支名称"""
        if not self.repo:
            return "unknown"
        try:
            return self.repo.active_branch.name
        except TypeError:
            # 处于分离HEAD状态
            return f"detached-{self.repo.head.commit.hexsha[:7]}"
        except Exception:
            return "unknown"

    def ensure_clean_state(self) -> bool:
        """确保仓库处于干净状态（没有未提交的更改）"""
        if not self.repo:
            return False
        
        try:
            if self.repo.is_dirty():
                # 有未提交的更改，自动提交
                self.log_callback("⚠️ 检测到未提交的更改，自动提交...", "WARNING")
                self.repo.index.add('*')
                self.repo.index.commit(f"Auto-commit: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
                self.log_callback("✅ 自动提交完成", "SUCCESS")
            return True
        except Exception as e:
            self.log_callback(f"❌ 确保仓库干净状态时出错: {e}", "ERROR")
            return False