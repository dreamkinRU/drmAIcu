import asyncio

import mistralai.workflows as workflows

from merge_gate_workflow import IssueOtpWorkflow, MergeGateWorkflow, RegisterOtpWorkflow, RequestGateWorkflow


async def main() -> None:
    await workflows.run_worker([IssueOtpWorkflow, MergeGateWorkflow, RegisterOtpWorkflow, RequestGateWorkflow])


if __name__ == "__main__":
    asyncio.run(main())
