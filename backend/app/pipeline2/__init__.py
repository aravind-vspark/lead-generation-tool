"""
Pipeline 2 - Volume Lead Generation
Apollo Direct ICP Search → Batch Queue → Daily Sending
"""

__version__ = "1.0.0"
__author__ = "VSpark Team"

__all__ = ['run_pipeline2', 'ApolloICPSearchTool', 'BatchEmailScheduler']


def __getattr__(name):
    """Lazy-load optional Pipeline 2 components without blocking the runner."""
    if name == "run_pipeline2":
        from .pipeline2_runner import run_pipeline2

        return run_pipeline2

    if name == "ApolloICPSearchTool":
        try:
            from .apollo_icp_search_tool import ApolloICPSearchTool
        except ModuleNotFoundError as exc:
            raise RuntimeError(
                "ApolloICPSearchTool requires optional CrewAI/embedchain dependencies. "
                "Use pipeline2_runner.run_pipeline2 for the standalone volume pipeline."
            ) from exc

        return ApolloICPSearchTool

    if name == "BatchEmailScheduler":
        from .batch_scheduler import BatchEmailScheduler

        return BatchEmailScheduler

    raise AttributeError(name)
