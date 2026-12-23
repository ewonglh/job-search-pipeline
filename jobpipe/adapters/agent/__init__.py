"""Who does the judgement half. Chosen by ``agent.runner`` in config.yaml."""
from jobpipe.adapters.agent.manual import ManualAgent
from jobpipe.adapters.agent.omp import CommandAgent

ADAPTERS = {"manual": ManualAgent, "omp": CommandAgent}


def get(config):
    return ADAPTERS[config["agent.runner"]](config)
