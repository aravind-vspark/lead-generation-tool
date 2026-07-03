import py_compile

py_compile.compile('pipeline_runner.py', doraise=True)
py_compile.compile('apollo_enrichment.py', doraise=True)
py_compile.compile('social_intent_analyzer.py', doraise=True)
print('OK - No syntax errors')
