import os
import json
import re
import time
import random
import threading
import requests
from collections import deque
from typing import List, Dict, Any, Optional, Tuple, Union
import tiktoken 

class RateLimiter:
    """
    一个简单的、线程安全的令牌桶速率限制器。
    """
    def __init__(self, requests_per_period: int, period_seconds: int, log_callback=print):
        self.requests_per_period = requests_per_period
        self.period_seconds = period_seconds
        self.request_timestamps = deque()
        self.lock = threading.Lock()
        self.log_callback = log_callback

    def acquire(self):
        """
        获取一个请求许可。如果速率超限，此方法将阻塞直到可以发出新请求。
        """
        with self.lock:
            while True:
                now = time.time()
                # 移除时间窗口之外的旧时间戳
                while self.request_timestamps and self.request_timestamps[0] <= now - self.period_seconds:
                    self.request_timestamps.popleft()

                if len(self.request_timestamps) < self.requests_per_period:
                    self.request_timestamps.append(now)
                    # 成功获取许可，跳出循环
                    break
                
                oldest_request_time = self.request_timestamps[0]
                time_to_wait = (oldest_request_time + self.period_seconds) - now
                
                if time_to_wait > 0:
                    self.log_callback(f"🚦 LLM速率限制：当前窗口请求已达上限({self.requests_per_period}/{self.period_seconds}s)，智能等待 {time_to_wait:.2f} 秒...", "INFO")
                    
                    self.lock.release()
                    time.sleep(time_to_wait)
                    self.lock.acquire()

class LLMService:
    """
    【V3 - 400错误立即终止版】
    一个封装了所有与LLM交互逻辑的服务类。
    """
    def __init__(self, config: dict, log_callback):
        self.config = config
        self._log = log_callback
        self.use_rate_limiter = self.config.get('use_rate_limiter', True)
        
        llm_config = self.config.get('llm_configs', {}).get(self.config.get('llm_provider', 'gemini'), {})
        requests_per_period = llm_config.get('requests_per_period', 60)
        period_seconds = llm_config.get('period_seconds', 60)
        
        self.rate_limiter = RateLimiter(
            requests_per_period=requests_per_period,
            period_seconds=period_seconds,
            log_callback=self._log
        )
        # --- 新增：初始化Tokenizer ---
        try:
            self.tokenizer = tiktoken.get_encoding("cl100k_base")
            self._log("✅ Tiktoken分词器加载成功。", "SUCCESS")
        except Exception:
            self.tokenizer = None
            self._log("⚠️ Tiktoken分词器加载失败，将使用字符数进行粗略估算。", "WARNING")

    def _check_token_limit(self, provider: str, messages: List[Dict]) -> bool:
        """
        在API调用前检查Token是否超限。返回 True 表示超限。
        """
        llm_config = self.config.get('llm_configs', {}).get(provider, {})
        token_limit = llm_config.get('token_limit', 40000)

        total_tokens = 0
        if self.tokenizer:
            for message in messages:
                total_tokens += len(self.tokenizer.encode(message.get('content', '')))
        else:
            for message in messages:
                content = message.get('content', '')
                total_tokens += len(content) * 1.5 
        
        self._log(f"  - [Token预检] 估算Token数: {int(total_tokens)} / 限制: {token_limit}", "DEBUG")

        if total_tokens > token_limit:
            self._log(f"  - ❌ [Token预检] 输入内容过长，已超过模型Token限制 ({int(total_tokens)} > {token_limit})。已中止本次LLM调用。", "ERROR")
            return True
        
        return False

    def robust_json_parser(self, llm_response: str) -> Optional[Dict]:
        """健壮的JSON解析器，处理LLM不完美的输出。"""
        if not llm_response: return None
        match = re.search(r'```(?:json)?\s*(.*?)\s*```', llm_response, re.DOTALL)
        json_str = match.group(1).strip() if match else llm_response
        
        start_index = json_str.find('{')
        end_index = json_str.rfind('}')
        if start_index != -1 and end_index != -1 and end_index > start_index:
            json_str = json_str[start_index : end_index + 1]
        else:
            return None
        
        try:
            return json.loads(json_str)
        except json.JSONDecodeError as e:
            self._log(f"    - ⚠️ JSON解码错误: {e}", "WARNING")
            return None        

    def call_llm(self, prompt: str, system_prompt: str, provider: str, use_json_output=True, backoff_seconds=0, max_retries=6) -> str:
        if self.use_rate_limiter:
            self.rate_limiter.acquire()

        llm_config = self.config.get('llm_configs', {}).get(provider)
        if not llm_config:
            self._log(f"LLM配置未找到: {provider}", "ERROR")
            return f"LLM调用失败: 未知的provider {provider}"

        api_url = llm_config.get('api_url')
        model = llm_config.get('model')
        
        headers_func = llm_config.get('get_headers')
        if not headers_func or not callable(headers_func):
            self._log(f"❌ 错误: provider '{provider}' 的配置中缺少 'get_headers' 函数。", "ERROR")
            return "LLM调用失败: 配置错误"
        headers = headers_func()

        messages = [{"role": "system", "content": system_prompt}, {"role": "user", "content": prompt}]
        
        if self._check_token_limit(provider, messages):
            return "LLM调用失败: 输入内容超过了模型的Token限制"

        data = {"model": model, "messages": messages}
        
        if use_json_output and model and 'deepseek' in model.lower():
            data["response_format"] = {"type": "json_object"}

        for attempt in range(max_retries + 1):
            try:
                if attempt > 0:
                    base_wait = backoff_seconds or 10
                    exponential_backoff = base_wait * (2 ** (attempt - 1))
                    jitter = random.uniform(0, base_wait * 0.3)
                    wait_time = min(exponential_backoff + jitter, 360)
                    self._log(f"LLM调用第{attempt}次重试，等待{wait_time:.1f}秒...", "INFO")
                    time.sleep(wait_time)
                
                response = requests.post(api_url, headers=headers, json=data, timeout=360)
                
                # --- 【【【核心修改：优先处理400错误并立即终止】】】 ---
                if response.status_code == 400:
                    error_message = "客户端请求错误 (400 Bad Request)"
                    try:
                        error_details = response.json()
                        error_message_detail = error_details.get('error', {}).get('message', str(error_details))
                        self._log(f"❌ LLM调用失败: {error_message} - {error_message_detail}", "ERROR")
                        # 直接返回，终止重试
                        return f"LLM调用失败: {error_message} - {error_message_detail}"
                    except json.JSONDecodeError:
                        self._log(f"❌ LLM调用失败: {error_message} - {response.text}", "ERROR")
                        # 直接返回，终止重试
                        return f"LLM调用失败: {error_message} - {response.text}"
                # --- 【修改结束】 ---

                if response.status_code == 429:
                    self._log(f"LLM API速率限制 (第{attempt+1}/{max_retries+1}次尝试)", "WARNING")
                    if attempt == max_retries:
                        return "LLM调用失败: API速率限制"
                    continue
                
                response.raise_for_status()
                result = response.json()
                content = result['choices'][0]['message']['content']
                
                if not content or not content.strip():
                    self._log(f"LLM返回空响应 (第{attempt+1}/{max_retries+1}次尝试)", "WARNING")
                    if attempt == max_retries: return ""
                    continue
                
                if attempt > 0:
                    self._log(f"LLM调用在第{attempt+1}次尝试后成功", "SUCCESS")
                return content
                
            except requests.exceptions.RequestException as e:
                self._log(f"LLM调用失败 (第{attempt+1}/{max_retries+1}次尝试): 网络错误 - {e}", "ERROR")
                if attempt == max_retries:
                    return f"LLM调用失败: 网络错误 - {e}"
                continue
            except Exception as e:
                self._log(f"LLM调用失败 (第{attempt+1}/{max_retries+1}次尝试): 未知错误 - {e}", "ERROR")
                if attempt == max_retries:
                    return f"LLM调用失败: 未知错误 - {e}"
                continue
        
        return "LLM调用失败: 重试机制异常"