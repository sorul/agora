import os

# Never let litellm fetch its remote price map during tests.
os.environ['LITELLM_LOCAL_MODEL_COST_MAP'] = 'True'
