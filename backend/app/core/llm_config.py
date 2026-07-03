"""
LLM Configuration - Groq (Fast & Free)
Uses Groq's Llama models for high-speed inference
"""

import os
from typing import Literal

# Strategy type
LLMStrategy = Literal["groq", "openai", "cheap"]

def get_llm(strategy: LLMStrategy = "groq", task: str = "general"):
    """
    Get the appropriate LLM based on strategy and task
    
    Strategies:
    - "groq": Groq Llama 3.1 70B (fast, free tier available)
    - "openai": GPT-4o (best quality)
    - "cheap": GPT-4o-mini (94% cheaper, 90% quality)
    
    Tasks:
    - "research": Prospecting, searching
    - "analysis": Enrichment, scoring
    - "writing": Email composition
    - "review": QA, evaluation
    - "general": Default
    """
    
    if strategy == "groq":
        return get_groq_llm()
    elif strategy == "cheap":
        return get_cheap_openai()
    else:  # openai
        return get_openai_llm()


# ==================== GROQ OPTIONS ====================

def get_groq_llm():
    """
    Groq Llama 3.3 70B - Fast inference, free tier
    Speed: 300+ tokens/sec
    Quality: Excellent for most tasks
    Cost: Free tier available
    """
    from langchain_groq import ChatGroq
    
    return ChatGroq(
        model="llama-3.3-70b-versatile",
        api_key=os.getenv("GROQ_API_KEY"),
        temperature=0.3
    )


# ==================== OPENAI OPTIONS ====================

def get_openai_llm():
    """
    OpenAI GPT-4o - Best quality
    Cost: $2.50/$10 per 1M tokens
    Quality: Excellent
    """
    from langchain_openai import ChatOpenAI
    
    return ChatOpenAI(
        model="gpt-4o",
        api_key=os.getenv("OPENAI_API_KEY"),
        temperature=0.7
    )


def get_cheap_openai():
    """
    OpenAI GPT-4o-mini - Cheapest option
    Cost: $0.15/$0.60 per 1M tokens (94% cheaper than GPT-4o)
    Quality: 90% of GPT-4o
    """
    from langchain_openai import ChatOpenAI
    
    return ChatOpenAI(
        model="gpt-4o-mini",
        api_key=os.getenv("OPENAI_API_KEY"),
        temperature=0.7
    )


# ==================== CONFIGURATION ====================

# Set your preferred strategy here
# Options: groq (Llama 3.1 70B), openai (GPT-4o), cheap (GPT-4o-mini)
DEFAULT_STRATEGY: LLMStrategy = "openai"  # Using OpenAI GPT-4o

# Task-specific overrides
# Using groq for analysis (fast, reliable for JSON generation tasks)
TASK_LLM_MAP = {
    "research": "openai",   # OpenAI GPT-4o
    "analysis": "groq",     # Groq Llama 3.3 70B (fast, reliable for structured output)
    "writing": "openai",    # OpenAI GPT-4o
    "review": "openai",     # OpenAI GPT-4o
    "general": "openai"     # OpenAI GPT-4o
}

def get_default_llm():
    """Get LLM with default strategy"""
    return get_llm(DEFAULT_STRATEGY)

def get_llm_for_task(task: str):
    """Get optimal LLM for specific task"""
    task_strategy = TASK_LLM_MAP.get(task, "groq")
    return get_llm(task_strategy, task)


# ==================== COST TRACKING ====================

COST_PER_1K_TOKENS = {
    "gpt-4o": {"input": 0.0025, "output": 0.01},
    "gpt-4o-mini": {"input": 0.00015, "output": 0.0006},
    "llama-3.3-70b-versatile": {"input": 0.0, "output": 0.0},  # Free tier
}

def estimate_cost(model: str, input_tokens: int, output_tokens: int) -> float:
    """Estimate cost for a model call"""
    if model not in COST_PER_1K_TOKENS:
        return 0.0
    
    costs = COST_PER_1K_TOKENS[model]
    input_cost = (input_tokens / 1000) * costs["input"]
    output_cost = (output_tokens / 1000) * costs["output"]
    
    return input_cost + output_cost


# ==================== TESTING ====================

if __name__ == "__main__":
    # Quick test
    print("🧪 Testing LLM Configuration...\n")
    
    # Test default
    print(f"Default strategy: {DEFAULT_STRATEGY}")
    llm = get_default_llm()
    print(f"Model: {llm.model if hasattr(llm, 'model') else llm.model_name}")
    
    # Test specific tasks
    print("\nTask-specific models:")
    for task in ["research", "analysis", "writing", "review"]:
        llm = get_llm_for_task(task)
        model_name = llm.model if hasattr(llm, 'model') else llm.model_name
        print(f"  {task}: {model_name}")
