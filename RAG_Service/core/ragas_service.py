# ragas_service.py
import os
import re
import random
import pandas as pd
from typing import List, Dict
from langchain.prompts import ChatPromptTemplate
from langchain_core.output_parsers import StrOutputParser
from datasets import Dataset
from ragas import evaluate
from ragas.run_config import RunConfig
import json
from ragas.metrics import (
    faithfulness, 
    answer_relevancy, 
    context_recall, 
    context_precision,
    answer_correctness
)
from ragas.testset import TestsetGenerator

from langchain.text_splitter import RecursiveCharacterTextSplitter
from langchain_openai import ChatOpenAI, OpenAIEmbeddings
from langchain_community.document_loaders import TextLoader, PyPDFLoader

from intelligent_integrator import IntelligentIntegrator


class RagasService:
    """一个封装所有Ragas评估功能的独立服务。"""

    def __init__(self, integrator: IntelligentIntegrator):
        self.integrator = integrator
        self.config = integrator.config
        self._log = integrator._log

    def _get_judge_and_embeddings(self, provider: str):

        llm_config = self.config.get('llm_configs', {}).get(provider, {})
        api_url = llm_config.get("api_url")
        model = llm_config.get("model")
        
        base_url = api_url
        if api_url and ("/chat/completions" in api_url or "/completions" in api_url):
            base_url = os.path.dirname(os.path.dirname(api_url))

        api_key = llm_config.get("api_key") 
        if not api_key:
            raise ValueError(f"未能为 Ragas 裁判 LLM ({provider}) 找到 API Key。请检查 .env 文件或系统环境变量。")

        judge_llm = ChatOpenAI(
            model=model, 
            api_key=api_key, 
            base_url=base_url, 
            temperature=0.0,
            max_retries=3,
            request_timeout=120
        )

        embedding_config = self.config.get('embedding_config', {})
        emb_base_url = embedding_config.get("api_url")
        emb_model = embedding_config.get("model_name")
        emb_api_key = embedding_config.get("api_key", "not-needed")
        
        judge_embeddings = OpenAIEmbeddings(model=emb_model, openai_api_key=emb_api_key, openai_api_base=emb_base_url)
        
        return judge_llm, judge_embeddings


    def generate_testset(self, doc_path: str, num_cases: int = None, use_ragas_generator: bool = None) -> pd.DataFrame:
        """
        生成测试用例，支持两种模式：
        1. RAGAS TestsetGenerator（推荐）- 使用稳定版本API
        2. 自定义 LLM 生成（备用）
        
        注意：此版本适用于RAGAS 0.1.21 或 0.2.8 稳定版本
        """
        # 从配置文件读取设置
        testset_config = self.config.get('testset_generator_config', {})
        if use_ragas_generator is None:
            use_ragas_generator = testset_config.get('use_ragas_generator', True)
        if num_cases is None:
            num_cases = testset_config.get('num_cases_per_batch', 20)
        
        self._log(f"🤖 RagasService: 开始从 '{doc_path}' 生成 {num_cases} 个测试用例...", "INFO")
        self._log(f"  - 📋 生成模式: {'RAGAS Generator (稳定版)' if use_ragas_generator else '自定义 LLM'}", "INFO")
        
        test_set_file = "ragas_test_set.json"
        
        # 1. 加载已有的测试用例
        existing_cases = []
        if os.path.exists(test_set_file):
            try:
                with open(test_set_file, 'r', encoding='utf-8') as f:
                    content = f.read()
                    if content.strip():
                        existing_cases = json.loads(content)
                self._log(f"  - 📂 已从 '{test_set_file}' 加载 {len(existing_cases)} 个现有测试用例。", "INFO")
            except (json.JSONDecodeError, IOError) as e:
                self._log(f"  - ⚠️ 读取 '{test_set_file}' 文件失败: {e}。将创建一个新文件。", "WARNING")
        
        existing_questions = {case['question'] for case in existing_cases}
        
        # 2. 从配置文件读取生成模型
        generator_provider = self.config.get('testset_generator_provider', 'siliconflow')
        self._log(f"  - 🔧 使用 '{generator_provider}' 作为生成模型。", "INFO")
        generator_llm, generator_embeddings = self._get_judge_and_embeddings(generator_provider)
        
        # 3. 加载文档
        try:
            if doc_path.lower().endswith('.pdf'):
                loader = PyPDFLoader(doc_path)
            else:
                loader = TextLoader(doc_path, encoding='utf-8')
            documents = loader.load()
            
            text_splitter = RecursiveCharacterTextSplitter(chunk_size=1000, chunk_overlap=200)
            split_documents = text_splitter.split_documents(documents)
            self._log(f"  - 📄 文档加载完成，分割为 {len(split_documents)} 个片段", "INFO")
            
        except Exception as e:
            self._log(f"❌ 文档加载环节出现严重错误: {e}", "ERROR")
            raise e
        
        newly_generated_cases = []
        
        if use_ragas_generator:
            self._log("  - 🚀 使用 RAGAS TestsetGenerator (稳定版) 生成测试集...", "INFO")
            
            try:
                from ragas.testset.generator import TestsetGenerator
                from ragas.testset.evolutions import simple, reasoning, multi_context
                self._log("  - ✅ 成功导入稳定版本的RAGAS API", "INFO")
                
                generator = TestsetGenerator.from_langchain(
                    generator_llm=generator_llm,
                    critic_llm=generator_llm,
                    embeddings=generator_embeddings
                )
                
                dist_config = testset_config.get('question_distribution', {})
                distributions = {
                    simple: dist_config.get('simple', 0.3),
                    reasoning: dist_config.get('reasoning', 0.4),
                    multi_context: dist_config.get('multi_context', 0.3)
                }
                
                # 【【【核心修改点：采用外部循环强制串行执行】】】
                self._log(f"  - ⚙️ 已切换到外部循环串行模式，将生成 {num_cases} 个测试用例...", "INFO")

                available_docs = list(split_documents)
                if not available_docs:
                    raise ValueError("文档分割后没有任何内容，无法生成测试用例。")

                for i in range(num_cases):
                    # 随机选择一个文档块用于生成，允许重复使用
                    doc_to_process = random.choice(available_docs)
                    
                    self._log(f"  -  ({i+1}/{num_cases}) 正在处理文档块生成1个测试用例...", "DEBUG")
                    
                    # 每次只生成1个测试用例
                    testset = generator.generate_with_langchain_docs(
                        documents=[doc_to_process], # 每次只传入一个文档块
                        test_size=1, # 每次只生成一个
                        distributions=distributions,
                        with_debugging_logs=False,
                        raise_exceptions=True # 在循环中建议设为True，以便捕获单个错误
                    )
                    
                    testset_df = testset.to_pandas()

                    for _, row in testset_df.iterrows():
                        question = row.get('question', '')
                        ground_truth = row.get('ground_truth', '')
                        if isinstance(ground_truth, list) and len(ground_truth) > 0:
                            ground_truth = ground_truth[0]
                        elif not isinstance(ground_truth, str):
                            ground_truth = str(ground_truth)

                        contexts = row.get('contexts', [])
                        if isinstance(contexts, str): contexts = [contexts]

                        if question and question not in existing_questions and ground_truth:
                            newly_generated_cases.append({
                                'question': question, 'ground_truth': ground_truth,
                                'contexts': contexts,
                                'evolution_type': row.get('evolution_type', 'unknown'),
                                'metadata': {'source': 'ragas_stable_serial'}
                            })
                            existing_questions.add(question)
                
                self._log(f"  - ✅ RAGAS Generator 成功生成 {len(newly_generated_cases)} 个新用例。", "SUCCESS")

            except ImportError as import_error:
                self._log(f"  - ❌ RAGAS稳定版本导入失败: {import_error}", "ERROR")
                use_ragas_generator = False
            except Exception as e:
                self._log(f"  - ⚠️ RAGAS Generator 失败: {e}，切换到备用方案...", "WARNING")
                import traceback
                self._log(f"  - 🔍 详细错误信息: {traceback.format_exc()}", "DEBUG")
                use_ragas_generator = False
        
        if not use_ragas_generator:
            # ========== 方案 B: 自定义 LLM 生成（备用）==========
            # (此部分代码保持不变)
            self._log("  - 🔄 使用自定义 LLM 生成方式...", "INFO")
            prompt_templates = {
                'simple': """基于以下内容，生成一个简单的事实型问题：...""",
                'reasoning': """基于以下内容，生成一个需要推理的问题：...""",
                'multi_hop': """基于以下内容，生成一个多跳问题：..."""
            }
            for i in range(num_cases):
                if not split_documents:
                    self._log("  - ⚠️ 文档分块为空，无法生成任何问题。", "WARNING")
                    break
                doc = random.choice(split_documents)
                question_type = random.choice(list(prompt_templates.keys()))
                prompt_template = prompt_templates[question_type]
                self._log(f"  - 🧠 ({i+1}/{num_cases}) 正在基于文档块生成 {question_type} 类型问题...", "DEBUG")
                try:
                    prompt = ChatPromptTemplate.from_template(prompt_template)
                    chain = prompt | generator_llm | StrOutputParser()
                    response_str = chain.invoke({"context": doc.page_content})
                    response_json = self._safe_parse_json(response_str)
                    if response_json and "question" in response_json and "ground_truth" in response_json:
                        if response_json['question'] not in existing_questions:
                            response_json['contexts'] = [doc.page_content]
                            response_json['evolution_type'] = response_json.get('type', question_type)
                            response_json['metadata'] = {
                                'source': 'custom_llm',
                                'document_source': doc.metadata.get('source', 'unknown')
                            }
                            newly_generated_cases.append(response_json)
                            existing_questions.add(response_json['question'])
                        else:
                            self._log(f"  - ⚠️ 生成了重复问题，跳过: {response_json['question'][:30]}...", "DEBUG")
                except Exception as e:
                    self._log(f"  - ❌ 生成问题时出错: {e}", "ERROR")
                    continue
            self._log(f"  - ✅ 自定义LLM成功生成 {len(newly_generated_cases)} 个新用例。", "SUCCESS")
        
        if newly_generated_cases:
            all_cases = existing_cases + newly_generated_cases
            try:
                with open(test_set_file, 'w', encoding='utf-8') as f:
                    json.dump(all_cases, f, ensure_ascii=False, indent=2)
                self._log(f"✅ 成功将 {len(newly_generated_cases)} 个新用例追加到 '{test_set_file}'。总计 {len(all_cases)} 个用例。", "SUCCESS")
            except IOError as e:
                self._log(f"❌ 保存测试用例失败: {e}", "ERROR")
        else:
            self._log("  - ⚠️ 本次运行未能生成任何新的测试用例。", "WARNING")
        
        self._log(f"🎯 生成总结:", "INFO")
        self._log(f"  - 新生成用例: {len(newly_generated_cases)}", "INFO")
        self._log(f"  - 现有用例总数: {len(existing_cases) + len(newly_generated_cases)}", "INFO")
        
        return pd.DataFrame(newly_generated_cases)


    def _safe_parse_json(self, response_str: str) -> dict:
        """
        安全地解析 JSON 字符串，支持多种格式
        """
        if not response_str or not isinstance(response_str, str):
            return None
        
        # 方法1：直接解析
        try:
            return json.loads(response_str.strip())
        except json.JSONDecodeError:
            pass
        
        # 方法2：提取 JSON 块（处理 markdown 代码块）
        json_pattern = r'```(?:json)?\s*(\{.*?\})\s*```'
        match = re.search(json_pattern, response_str, re.DOTALL)
        if match:
            try:
                return json.loads(match.group(1))
            except json.JSONDecodeError:
                pass
        
        # 方法3：提取花括号内容
        brace_pattern = r'\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\}'
        matches = re.findall(brace_pattern, response_str)
        for match in matches:
            try:
                return json.loads(match)
            except json.JSONDecodeError:
                continue
        
        return None

    def run_evaluation(self, test_set: List[Dict], provider: str) -> pd.DataFrame:
        """
        【【【最终稳定版】】】
        对给定的测试集运行完整的Ragas评估。
        整合了上下文减负、降速运行和健壮的错误处理逻辑。
        """
        self._log(f"📊 RagasService: 开始对 {len(test_set)} 个用例进行评估...", "INFO")
        
        evaluation_data = []
        for i, item in enumerate(test_set):
            question = item["question"]
            self._log(f"  ({i+1}/{len(test_set)}) 正在运行RAG: {question[:30]}...", "DEBUG")
            
            try:
                answer, _, raw_chunk_contexts = self.integrator._answer_single_query(question)
                
                cleaned_contexts = []
                max_context_length_per_item = 3000
                total_context_length = 0
                max_total_context_length = 12000

                for ctx in raw_chunk_contexts:
                    cleaned_ctx = re.sub(r'\(cid:\d+\)', '', ctx)
                    truncated_ctx = cleaned_ctx[:max_context_length_per_item]
                    if total_context_length + len(truncated_ctx) > max_total_context_length:
                        self._log(f"    - 上下文总长度达到 {max_total_context_length} 上限，已截断。", "DEBUG")
                        break
                    cleaned_contexts.append(truncated_ctx)
                    total_context_length += len(truncated_ctx)
                
                evaluation_data.append({
                    "question": question,
                    "answer": answer,
                    "contexts": cleaned_contexts,
                    "ground_truth": item["ground_truth"]
                })

            except Exception as e:
                self._log(f"  ❌ RAG在处理问题 '{question}' 时出错: {e}", "ERROR")
                evaluation_data.append({
                    "question": question, 
                    "answer": f"RAG Error: {e}",
                    "contexts": [],
                    "ground_truth": item["ground_truth"]
                })

        dataset = Dataset.from_list(evaluation_data)
        judge_llm, judge_embeddings = self._get_judge_and_embeddings(provider)
        
        metrics = [
            faithfulness, 
            answer_relevancy, 
            context_recall, 
            context_precision,
            answer_correctness
        ]
        self._log("🚀 RagasService: 开始调用 evaluate 函数 (已配置为单线程模式)...", "INFO")
        
        run_config = RunConfig(max_workers=1)

        result = evaluate(
            dataset=dataset,
            metrics=metrics,
            llm=judge_llm,
            embeddings=judge_embeddings,
            run_config=run_config,
            raise_exceptions=False
        )
        
        self._log("✅ RagasService: 评估完成！", "SUCCESS")
        
        result_df = result.to_pandas()
        if "question" not in result_df.columns:
            result_df.insert(0, "question", [item["question"] for item in evaluation_data])
        return result_df
