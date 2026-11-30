import asyncio

import mistralai.workflows as workflows

from merge_gate_workflow import MergeGateWorkflow


async def main() -> None:
    await workflows.run_worker([MergeGateWorkflow])


if __name__ == "__main__":
    asyncio.run(main())
