"""Where the owner's approval is given. Chosen by ``approval`` in config.yaml."""
from jobpipe.adapters.vcs.github import GitHubApproval
from jobpipe.adapters.vcs.local import LocalApproval

ADAPTERS = {"github": GitHubApproval, "local": LocalApproval}


def get(config):
    return ADAPTERS[config["approval"]](config)
