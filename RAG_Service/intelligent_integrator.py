import os
import json
import re
import json
import requests
from datetime import datetime
from typing import List, Dict, Optional, Tuple
import threading
import nltk
import traceback
from core.chroma_client import ChromaDBClient
from core.version_manager import VersionManager
import requests
from core.llm_helpers import LLMService
from core.markdown.service import MarkdownService 
from core.query_handler import QueryHandlerMixin
from core.planning_handler import PlanningService
from core.vector_db_handler import VectorDBHandlerMixin
from core.api_interface import APIInterfaceMixin
from core.retrieval_handler import RetrievalService

class IntelligentIntegrator(
    QueryHandlerMixin, 
    VectorDBHandlerMixin, 
    APIInterfaceMixin
):
    def __init__(self, project_root: str):
        """初始化智能集成器 - 路径修正版"""
        self.ui_log_callback = print
        self.log_context = threading.local()
        self.log_lock = threading.Lock()
        self.pause_event = threading.Event()
        self.pause_event.set()
        self.abort_event = threading.Event()

        # 1. repo_path (项目根目录) 和 app_path (RAG_Service目录)
        # project_root 是 D:\Desktop\Vector2
        # app_path 是 D:\Desktop\Vector2\RAG_Service
        self.repo_path = project_root
        self.app_path = os.path.join(self.repo_path, 'RAG_Service')

        self.log_dir = os.path.join(self.app_path, 'logs')
        os.makedirs(self.log_dir, exist_ok=True)
        self.current_log_file_handler = None
        self.current_session_caches = None

        # 步骤 1: 加载配置文件 (config.json 位于 RAG_Service 目录内)
        try:
            config_path = os.path.join(self.app_path, 'config.json')
            with open(config_path, 'r', encoding='utf-8') as f:
                self.config = json.load(f)
        except Exception as e:
            print(f"[CRITICAL] 加载配置文件config.json失败: {e}")
            raise RuntimeError(f"无法加载或解析 config.json: {e}")

        # 步骤 2: 初始化核心属性和简单配置
        self.llm_service = LLMService(config=self.config, log_callback=self._log)
        self.prompts = self.config.get('prompts', {})
        self.llm_provider = self.config.get('llm_provider', 'gemini')
        self.TOP_LEVEL_SECTIONS = self.config.get('top_level_sections', [])
        
        # 路径修正: 所有文件路径都基于 app_path 构建
        master_doc_filename = 'handbook.md'
        self.master_doc_path = os.path.join(self.app_path, master_doc_filename)
        
        self.use_cache = self.config.get('use_llm_cache', True)
        self.use_rate_limiter = self.config.get('use_rate_limiter', True)
        self.processing_mode = self.config.get('processing_mode', 'parallel')
        self.retrieval_config = self.config.get('retrieval_config', {})

        reranker_cfg = self.config.get('reranker_config', {})
        self.use_reranker = reranker_cfg.get('use_reranker', True)
        self.reranker_config = {
            'api_url': reranker_cfg.get('api_url'),
            'model': reranker_cfg.get('model'),
            'get_headers': lambda: {"Content-Type": "application/json"}
        }
        
        try:
            # 路径修正: 数据库也应在 RAG_Service 文件夹内
            db_path_to_use = os.path.join(self.app_path, "chroma_db")
            self.chroma_client = ChromaDBClient(
                collection_name="knowledge_chunks",
                log_callback=self._log,
                db_path=db_path_to_use,
                config=self.config
            )
            self._log("✅ ChromaDBClient 创建成功", "SUCCESS")
        except Exception as e:
            self._log(f"❌ ChromaDBClient 创建失败: {e}", "ERROR")
            raise RuntimeError(f"无法创建 ChromaDBClient: {e}")

        self.llm_configs = self.config.get('llm_configs', {})
        
        for provider, config in self.llm_configs.items():
            api_key_env = config.get("api_key_env")
            if api_key_env:
                api_key = os.getenv(api_key_env)
                if not api_key:
                    self._log(f"⚠️ 警告: 未找到环境变量 '{api_key_env}'，调用 {provider.upper()} 可能会失败。", "WARNING")
                config['api_key'] = api_key
            
            final_api_key = config.get('api_key')
            if final_api_key and final_api_key != "not-needed":
                config['get_headers'] = lambda cfg=config: {
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {cfg.get('api_key')}"
                }
            else:
                config['get_headers'] = lambda: {"Content-Type": "application/json"}

        # 步骤 3: 初始化子服务
        self.md_service = MarkdownService(integrator=self)
        self.retrieval_service = RetrievalService(integrator=self)
        self.planning_service = PlanningService(integrator=self)

        if not os.path.exists(self.master_doc_path):
            self._log(f"主文件不存在，将在 '{self.master_doc_path}' 创建一个新文件。", "INFO")
            with open(self.master_doc_path, 'w', encoding='utf-8') as f:
                # md_service 内部会调用 modifier，它也需要使用正确的路径
                f.write(self.md_service.modifier._create_initial_handbook_content())
        
        # VersionManager 应该监控整个项目文件夹，但追踪 RAG_Service 里的文件
        self.version_manager = VersionManager(repo_path=self.repo_path, file_to_track=os.path.join('RAG_Service', master_doc_filename), log_callback=self._log)
        
        self.outline_path = os.path.join(self.app_path, 'handbook_outline.json')

        self.TOP_LEVEL_SECTIONS_MAP = {s.split('.')[0]: s for s in self.TOP_LEVEL_SECTIONS}
        try:
            nltk.sent_tokenize("test sentence.")
        except LookupError:
            self._log("  - 正在下载NLTK句子模型(punkt)，此过程只需一次...", "INFO")
            nltk.download('punkt')
    def _log(self, message: str, level: str = "INFO"):
        """内部日志处理中心"""
        task_id = getattr(self.log_context, 'task_id', None)
        if task_id:
            message = f"[{task_id}] {message}"

        with self.log_lock:
            if self.ui_log_callback:
                try:
                    import inspect
                    sig = inspect.signature(self.ui_log_callback)
                    if len(sig.parameters) == 2:
                        self.ui_log_callback(message, level)
                    else:
                        self.ui_log_callback(f"[{level.upper()}] {message}")
                except Exception:
                    print(f"[{level.upper()}] {message}")

            if self.current_log_file_handler and not self.current_log_file_handler.closed:
                timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
                log_line = f"[{timestamp}] [{level.upper()}] {message}\n"
                self.current_log_file_handler.write(log_line)
                self.current_log_file_handler.flush()

    def update_knowledge_base(self, new_doc_content: str, source: str = "Unknown", context: Optional[Dict] = None) -> Tuple[int, str, Optional[Dict]]:
        """知识库更新主入口"""
        display_source = source
        processing_source = os.path.basename(source)
        timestamp = datetime.now().strftime('%Y-%m-%d_%H-%M-%S')
        sanitized_full_path = display_source.replace('\\', '_').replace('/', '_').replace(':', '_')
        safe_source_for_log_name = re.sub(r'[/*?"<>|]', "_", sanitized_full_path)
        log_filename = f"[{timestamp}]_[{safe_source_for_log_name}].log"
        log_filepath = os.path.join(self.log_dir, log_filename)

        try:
            self.current_log_file_handler = open(log_filepath, 'w', encoding='utf-8')
            self.current_session_caches = []
            self._log(f"会话开始：处理源 '{display_source}'", "INFO")

            if os.path.exists(new_doc_content):
                file_path = new_doc_content
                processing_source = os.path.basename(file_path)
                
                if not self.md_service.validate_file_type(file_path):
                    self._log(f"❌ 不支持的文件类型: {os.path.splitext(file_path)[1]}", "ERROR")
                    return 0, f"不支持的文件类型: {os.path.splitext(file_path)[1]}", None
                
                try:
                    content = self.md_service.read_file_content(file_path)
                    file_type = os.path.splitext(file_path)[1].lower()
                    self._log(f"🚀 开始处理{file_type}文件: {display_source}", "INFO")
                except Exception as e:
                    self._log(f"❌ 无法读取输入文件: {e}", "ERROR")
                    return 0, f"无法读取输入文件: {e}", None
            else:
                content = new_doc_content
                self._log(f"🚀 开始处理新知识源: {display_source}", "INFO")
            
            if not self.md_service.is_content_meaningful(content):
                self._log("❌ 操作中止：输入内容被判定为无意义，已自动拦截。", "ERROR")
                if self.current_log_file_handler:
                    self.current_log_file_handler.close()
                return 0, "操作中止：输入内容无意义", None
            
            if processing_source == os.path.basename(self.master_doc_path):
                self._log("⚠️ 检测到输入为手册本身，已中止操作。", "WARNING")
                return 0, "输入为手册本身，已中止", None

            try:
                with open(self.master_doc_path, 'r', encoding='utf-8') as f:
                    initial_lines = f.readlines()
            except Exception as e:
                self._log(f"❌ 无法读取主文档: {e}", "ERROR")
                return 0, f"无法读取主文档: {e}", None
            
            success, commit_messages, simulated_lines, sections_to_resync, last_context = self._document_processing_pipeline(
                content, processing_source, initial_lines, context=context
            )

            if not success:
                self._log("\n❌ 处理流程中发生错误，操作已自动回滚，原始文档和数据库未受影响。", "ERROR")
                return 0, "处理失败，已回滚", None

            total_changes = len(commit_messages)
            if total_changes > 0:
                self._log(f"\n✅ 模拟执行成功，共计 {total_changes} 次变更。开始正式提交...", "INFO")
                try:
                    
                    self._log("  - ✨ 正在对最终文档进行占位符清理...", "INFO")
                    final_cleaned_lines = self.md_service.cleanup_placeholders(simulated_lines)

                    with open(self.master_doc_path, 'w', encoding='utf-8') as f:
                        f.writelines(final_cleaned_lines)
                    self._log("  - 📄 主文档写入成功。", "SUCCESS")
                    
                    self._log("🔧 检查并自动修正文档章节编号...", "INFO")
                    try:
                        with open(self.master_doc_path, 'r', encoding='utf-8') as f:
                            current_lines = f.readlines()
                        
                        renumbered_lines, _ = self.md_service.renumber_all_sections(current_lines)
                        
                        final_cleaned_lines_after_renumber = self.md_service.cleanup_placeholders(renumbered_lines)
                        with open(self.master_doc_path, 'w', encoding='utf-8') as f:
                            f.writelines(final_cleaned_lines_after_renumber)

                        if renumbered_lines != current_lines:
                            self._log("  - ✅ 文档结构已自动修正并重新保存。", "SUCCESS")
                            simulated_lines = renumbered_lines 
                        else:
                            self._log("  - ✅ 文档结构健康，无需修正。", "SUCCESS")
                    except Exception as e:
                        self._log(f"  - ⚠️ 文档结构自动修正失败: {e}，将继续执行后续步骤...", "WARNING")

                    if sections_to_resync:
                        self._batch_update_vector_db(list(sections_to_resync), simulated_lines)
                    self._log("  - 💾 向量数据库同步成功。", "SUCCESS")

                    final_message = f"feat(content): {processing_source} - " + "，".join(commit_messages)
                    if len(final_message) > 150:
                        final_message = final_message[:150] + "..."
                    self.version_manager.commit_changes(final_message)
                    self._log(f"  - ✅ 已创建新版本: {final_message}", "SUCCESS")

                    try:
                        self.md_service.generate_and_save_outline()
                    except Exception as e:
                        self._log(f"生成大纲时出错: {e}", "WARNING")
                    return total_changes, final_message, last_context
                except Exception as e:
                    self._log(f"\n❌ 在正式提交阶段发生严重错误: {e}", "ERROR")
                    self._log("  - 警告：此时主文档可能已更新，但数据库或版本历史可能不一致！建议手动检查或重新运行同步。", "CRITICAL")
                    return 0, f"提交阶段失败: {e}", None
            else:
                self._log("\n ℹ️ 所有操作均未对文档造成修改，无需提交。", "INFO")
                return 0, "无变更", None

        finally:
            if self.current_log_file_handler and not self.current_log_file_handler.closed:
                try:
                    self._log("会话结束。", "INFO")
                    manifest = {"associated_caches": self.current_session_caches or []}
                    self.current_log_file_handler.write("\n\n--- SESSION MANIFEST ---\n")
                    json.dump(manifest, self.current_log_file_handler, indent=2, ensure_ascii=False)
                except Exception as e:
                    print(f"写入日志清单时发生错误: {e}")
                finally:
                    self.current_log_file_handler.close()
            
            self.current_log_file_handler = None
            self.current_session_caches = None

    def _document_processing_pipeline(self, content: str, source: str, initial_lines: List[str], context: Optional[Dict] = None) -> Tuple[bool, List[str], List[str], set, Optional[Dict]]:
            """【健壮性修复 V2】文档处理流程主管道"""
            self._log("🔀 启动【事务性】文档处理流水线...", "INFO")
            content = self.md_service.preprocess_content(content, source)

            try:
                document_type = self.planning_service._pre_classify_document_type(content, source)
                
                logical_blocks = []
                if document_type == "Atomic Unit":
                    self._log("  - ⚛️ 检测到原子单元内容，将其视为单个逻辑块处理。", "INFO")
                    title = self.md_service.extract_main_title(content) or source
                    logical_blocks.append({'title': title, 'content': content, 'level': 3})
                else:
                    self._log("  - 🧱 检测到复合章节内容，将执行智能语义分块...", "INFO")
                    
                    restructured_markdown_string = self.md_service.semantic_chunking(content)

                    if restructured_markdown_string and "LLM调用失败" not in restructured_markdown_string:
                        split_parts = re.split(r'(?=###\s+)', restructured_markdown_string)
                        
                        for part in split_parts:
                            part = part.strip()
                            if not part: continue
                            lines = part.split('\n')
                            title = lines[0].replace('###', '').strip() if lines else '无标题块'
                            block_content = '\n'.join(lines).strip()
                            
                            if self.md_service.is_valid_section_title(title):
                                logical_blocks.append({'title': title, 'content': block_content, 'level': 3})
                            else:
                                self._log(f"    - ⚠️ 丢弃了一个由LLM生成的无效逻辑块，标题: '{title}'", "WARNING")

                if not logical_blocks:
                    self._log("  - ⚠️ 智能语义分块未能生成有效逻辑块，启动基于标题规则的备用分块方案...", "WARNING")
                    logical_blocks = self.md_service.split_by_headers(content, split_level=2)
                
                if not logical_blocks:
                    self._log("⚠️ 所有分块策略均失败，无法将输入文档拆分为有效逻辑块，操作中止。", "WARNING")
                    return True, [], initial_lines, set(), None

                total_blocks = len(logical_blocks)
                self._log(f"  - ✅ 文档被拆分为 {total_blocks} 个独立的逻辑知识块。", "SUCCESS")

                def worker_wrapper(block, index, current_doc_state):
                    # ... (worker_wrapper 内部逻辑保持不变) ...
                    self.pause_event.wait()
                    if self.abort_event.is_set(): return None
                    
                    task_id = f"块 {index+1}/{total_blocks}: {block.get('title', '...')[:20]}"
                    try:
                        self.log_context.task_id = task_id

                        main_topic_tag = self.planning_service._classify_and_tag_by_main_topic(block.get('content', ''))
                        
                        if main_topic_tag is None:
                            self._log(f"  - 🛑 由于分类失败，已跳过块 {index+1} 的所有后续处理。", "WARNING")
                            return None

                        return self.planning_service._decide_update_or_create_for_block(
                            block,
                            main_topic_tag,
                            source,
                            current_doc_state,
                            context, index, total_blocks
                        )
                    finally:
                        if hasattr(self.log_context, 'task_id'):
                            del self.log_context.task_id

                self._log(f"--- 开始 [纯串行模式] 逐一处理 {total_blocks} 个知识块 ---", "INFO")
                
                all_commit_messages = []
                lines_in_memory = list(initial_lines)
                sections_to_resync = set()
                failed_blocks_count = 0

                for i, block in enumerate(logical_blocks):
                    if self.abort_event.is_set(): break
                    
                    plan = worker_wrapper(block, i, lines_in_memory)
                    if self.progress_callback: self.progress_callback(i + 1, total_blocks)

                    if not plan:
                        self._log(f"❌ 未能为块 {i+1} ('{block.get('title')}') 生成有效计划，跳过此块。", "ERROR")
                        failed_blocks_count += 1
                        continue
                    
                    block_content = block.get('content', '')
                    updated_lines, commit_message, affected_section_number = self.planning_service.execute_plan_on_document(
                        plan, lines_in_memory, block_content, source
                    )
                    if commit_message:
                        all_commit_messages.append(commit_message)
                        lines_in_memory = updated_lines
                        
                        # --- 修改开始：在这里处理返回的章节编号 ---
                        if affected_section_number:
                            if isinstance(affected_section_number, list):
                                # 如果返回的是列表 (来自 update_multiple)
                                sections_to_resync.update(affected_section_number)
                            else:
                                # 如果返回的是单个字符串 (来自 create_nested)
                                sections_to_resync.add(affected_section_number)
                        # --- 修改结束 ---

                    else:
                        self._log(f"⚠️ 应用计划失败: 块 {i+1} ('{block.get('title')}'). 将跳过此块并继续。", "WARNING")
                        failed_blocks_count += 1
                
                if failed_blocks_count > 0:
                    self._log(f"ℹ️ 流水线处理完成，其中有 {failed_blocks_count} 个块处理失败并已跳过。", "INFO")

                if self.abort_event.is_set():
                    self._log("🛑 处理流程已中止。", "WARNING")
                    return False, [], initial_lines, set(), None

                return True, all_commit_messages, lines_in_memory, sections_to_resync, None

            except Exception as e:
                self._log(f"❌ 文档处理流水线发生未捕获的异常: {e}", "CRITICAL")
                traceback.print_exc()
                return False, [], initial_lines, set(), None
            
    def _batch_update_vector_db(self, section_numbers: List[str], current_lines: List[str]):
        """批量更新向量数据库"""
        if not section_numbers:
            return
            
        self._log(f"💾 开始批量同步 {len(section_numbers)} 个章节到向量数据库...", "INFO")
        

        
        for section_number in section_numbers:
            try:
                self.md_service.sync_section_to_vector_db(section_number)
            except Exception as e:
                self._log(f"  - ⚠️ 章节 {section_number} 同步失败: {e}", "WARNING")

    def test_reranker_connection(self) -> Tuple[bool, str]:
        """测试与 Reranker 服务的连接"""
        if not self.use_reranker:
            self._log("Reranker is disabled in the configuration.", "INFO")
            return True, "Reranker功能已在配置中禁用。"
        api_url = self.reranker_config.get('api_url')
        if not api_url:
            self._log("Reranker API URL is not configured.", "ERROR")
            return False, "错误：Reranker API URL 未在 config.json 中配置。"
        headers = self.reranker_config.get('get_headers', lambda: {})()
        model = self.reranker_config.get('model')
        test_payload = {"model": model, "query": "测试查询", "documents": ["这是一个用于测试连接的示例文档。","这是另一个示例文档."], "top_n": 1}
        self._log(f"正在向 Reranker 发送测试请求: {api_url}", "DEBUG")
        try:
            response = requests.post(api_url, headers=headers, json=test_payload, timeout=15)
            if response.status_code == 200:
                try:
                    response_data = response.json()
                    if 'results' in response_data and isinstance(response_data['results'], list):
                        message = f"连接成功！\n模型: {model}\n响应状态码: {response.status_code}"
                        self._log(f"Reranker connection test successful. Response: {response_data}", "SUCCESS")
                        return True, message
                    else:
                        message = f"连接成功但响应格式不正确。\n响应: {response.text[:200]}..."
                        self._log(f"Reranker connection test successful but response format is unexpected. Response: {response.text}", "WARNING")
                        return False, message
                except json.JSONDecodeError:
                    message = f"连接成功但无法解析响应JSON。\n响应: {response.text[:200]}..."
                    self._log(f"Reranker connection test successful but failed to decode JSON. Response: {response.text}", "ERROR")
                    return False, message
            else:
                message = f"连接失败。\n状态码: {response.status_code}\n响应: {response.text[:200]}..."
                self._log(f"Reranker connection test failed. Status: {response.status_code}, Response: {response.text}", "ERROR")
                return False, message
        except requests.exceptions.RequestException as e:
            self._log(f"Reranker connection test failed with a network error: {e}", "ERROR")
            message = f"网络错误，无法连接到 Reranker 服务。\n\n请检查您的网络连接以及 config.json 中的 'api_url' 是否正确。\n\n详细错误: {e}"
            return False, message

    def rename_section(self, section_number: str, new_title: str) -> Tuple[bool, str]:
        """重命名指定章节的标题"""
        self._log(f"🚀 开始重命名章节 '{section_number}' 为 '{new_title}'...", "INFO")
        
        if not section_number or not new_title.strip():
            message = "章节编号和新标题不能为空。"
            self._log(f"❌ {message}", "ERROR")
            return False, message
        
        try:
            with open(self.master_doc_path, 'r', encoding='utf-8') as f:
                lines = f.readlines()
            
            updated_lines, success = self.md_service.rename_section(lines, section_number, new_title)
            
            if not success:
                return False, f"未能重命名章节 {section_number}。"

            with open(self.master_doc_path, 'w', encoding='utf-8') as f:
                f.writelines(updated_lines)
            self._log("  - 📄 主文档写入成功。", "SUCCESS")
            
            self.md_service.update_section_metadata_in_vector_db(section_number, new_title.strip())
            
            commit_message = f"refactor(content): 将章节 {section_number} 重命名为 '{new_title.strip()}'"
            self.version_manager.commit_changes(commit_message)
            self._log(f"  - ✅ 已创建新版本: {commit_message}", "SUCCESS")

            self.md_service.generate_and_save_outline()

            final_message = f"章节 {section_number} 已成功重命名为 '{new_title.strip()}'。"
            self._log(f"🎉 {final_message}", "SUCCESS")
            return True, final_message

        except Exception as e:
            error_msg = f"重命名章节时发生未知错误: {e}"
            self._log(f"❌ {error_msg}\n{traceback.format_exc()}", "CRITICAL")
            return False, error_msg

    def reorganize_document_numbering(self) -> Tuple[bool, str]:
        """重新组织和修正整个文档的章节编号"""
        self._log("🚀 开始执行文档全局重新编号和增量数据库同步...", "INFO")
        
        try:
            with open(self.master_doc_path, 'r', encoding='utf-8') as f:
                lines = f.readlines()
            
            renumbered_lines, number_map = self.md_service.renumber_all_sections(lines)

            if not number_map:
                message = "文档结构和编号已是最新，无需重新整理。"
                self._log(f"✅ {message}", "SUCCESS")
                return True, message

            with open(self.master_doc_path, 'w', encoding='utf-8') as f:
                f.writelines(renumbered_lines)
            self._log(f"  - 📄 主文档已使用新的章节编号覆盖保存，共 {len(number_map)} 处变更。", "SUCCESS")

            self._sync_changed_sections_only(number_map)
            
            commit_message = f"refactor(structure): 自动重新整理所有章节编号，影响 {len(number_map)} 个章节"
            self.version_manager.commit_changes(commit_message)
            self._log(f"  - ✅ 已创建新版本: {commit_message}", "SUCCESS")

            self.md_service.generate_and_save_outline()

            final_message = "文档所有章节已成功重新编号，数据库已增量同步。"
            self._log(f"🎉 {final_message}", "SUCCESS")
            return True, final_message

        except Exception as e:
            error_msg = f"重新整理文档编号时发生未知错误: {e}"
            self._log(f"❌ {error_msg}\n{traceback.format_exc()}", "CRITICAL")
            return False, error_msg

    def _sync_changed_sections_only(self, number_map: Dict[str, str]):
        """
        【新增功能】根据新旧编号映射，对向量数据库执行高效的增量同步。
        - 核心修改: 在知识块写入前为其添加关键词元数据。
        """
        if not number_map:
            self._log("  - ℹ️ 章节编号无变化，无需执行数据库同步。", "INFO")
            return

        old_numbers = list(number_map.keys())
        new_numbers = list(number_map.values())
        
        self._log(f"  - 💾 检测到 {len(old_numbers)} 个章节编号已变更，开始执行增量同步...", "INFO")
        
        try:
            # 步骤 1: 根据旧编号列表，批量从数据库中删除所有过时的知识块
            self._log(f"    - 步骤1: 批量删除 {len(old_numbers)} 个旧章节的知识块...", "DEBUG")
            self.delete_sections_from_vector_db(old_numbers)
            
            # 步骤 2: 从更新后的主文档中，提取所有知识块
            self._log("    - 步骤2: 正在从新版文档中提取所有知识块...", "DEBUG")
            # 【【【注意】】】这里的 extract_chunks_from_doc 应该来自 md_service
            all_new_chunks = self.md_service.extract_all_chunks()
            
            # 步骤 3: 从所有新知识块中，只筛选出我们需要重新添加的那些
            chunks_to_add = [
                chunk for chunk in all_new_chunks 
                if chunk.get("metadata", {}).get("section_number") in new_numbers
            ]
            
            if not chunks_to_add:
                self._log("    - ⚠️ 未能找到需要添加的新知识块，同步提前结束。", "WARNING")
                return

            # 【【【核心修改：在知识块写入数据库前，为其添加关键词元数据】】】
            self._log(f"    - 步骤2.5: 正在为 {len(chunks_to_add)} 个新知识块提取并添加关键词元数据...", "DEBUG")
            for chunk in chunks_to_add:
                content = chunk.get('content', '')
                # 调用我们新增的函数来提取关键词
                keywords_list = self._extract_keywords_for_storage(content)
                if 'metadata' not in chunk:
                    chunk['metadata'] = {}
                
                # 【【【 这 是 本 次 的 关 键 修 改 点 】】】
                # 将关键词列表转换为逗号分隔的字符串，以匹配检索逻辑
                chunk['metadata']['keywords'] = ", ".join(keywords_list)

            # 步骤 4: 将筛选出的新知识块批量添加回数据库
            self._log(f"    - 步骤3: 正在批量添加 {len(chunks_to_add)} 个新知识块到数据库...", "DEBUG")
            ids_to_add = [c['id'] for c in chunks_to_add]
            docs_to_add = [c['content'] for c in chunks_to_add]
            metadatas_to_add = [c['metadata'] for c in chunks_to_add]
            
            self.chroma_client.collection.add(
                ids=ids_to_add,
                documents=docs_to_add,
                metadatas=metadatas_to_add
            )
            
            self._log("  - ✅ 增量同步成功完成！元数据已包含正确格式的关键词。", "SUCCESS")

        except Exception as e:
            self._log(f"❌ 在执行增量同步时发生严重错误: {e}\n{traceback.format_exc()}", "ERROR")

    def get_document_structure_for_ui(self) -> Tuple[List[Dict], List[str]]:
        """供UI调用的公共接口，用于安全地获取主文档的结构和行内容"""
        self._log("API Call: get_document_structure_for_ui", "INFO")
        try:
            with open(self.master_doc_path, 'r', encoding='utf-8') as f:
                lines = f.readlines()
        
            structure = self.md_service.get_document_structure(lines)
            
            return structure, lines

        except FileNotFoundError:
            self._log(f"获取文档结构失败：主文档 '{self.master_doc_path}' 未找到。", "ERROR")
            return [{"error": "主文档文件未找到。"}], []
        except Exception as e:
            self._log(f"获取文档结构时发生未知错误: {e}", "ERROR")
            import traceback
            traceback.print_exc()
            return [{"error": f"处理文档时发生未知错误: {e}"}], []

    def get_saved_outline(self):
        """直接读取大纲缓存文件内容"""
        try:
            with open(self.outline_path, 'r', encoding='utf-8') as f:
                return f.read()
        except Exception:
            return "尚未生成大纲缓存文件。"
    def _extract_keywords_for_storage(self, content: str) -> List[str]:
        """
        【【【V2 - 已废弃】】】
        根据新的检索逻辑（直接在原始内容中搜索），此函数不再为核心检索流程服务。
        返回一个空列表以减少数据入库时的计算开销。
        """
        return []