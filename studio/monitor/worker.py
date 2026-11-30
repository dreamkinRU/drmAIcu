import asyncio

import mistralai.workflows as workflows

from monitor_workflow import RepoMonitorWorkflow


async def main() -> None:
    await workflows.run_worker([RepoMonitorWorkflow])


if __name__ == "__main__":
    asyncio.run(main())
