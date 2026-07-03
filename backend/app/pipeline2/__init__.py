"""
Pipeline 2 - Volume Lead Generation
Apollo Direct ICP Search → Batch Queue → Daily Sending
"""

__version__ = "1.0.0"
__author__ = "VSpark Team"

from .pipeline2_runner import run_pipeline2
from .apollo_icp_search_tool import ApolloICPSearchTool
from .batch_scheduler import BatchEmailScheduler

__all__ = ['run_pipeline2', 'ApolloICPSearchTool', 'BatchEmailScheduler']
