# Admission experiment results

The table aggregates the three fixed seeds. `n` is the actual number of completed jobs.

| Policy | Tenant | Class | n | p50 wait, ms | p95 wait, ms | max wait, ms |
| --- | --- | --- | ---: | ---: | ---: | ---: |
| FIFO | tenant-a | long | 72 | 57000 | 121000 | 128000 |
| FIFO | tenant-a | short | 72 | 73500 | 124000 | 136000 |
| FIFO | tenant-b | long | 30 | 29000 | 115000 | 128000 |
| FIFO | tenant-b | short | 30 | 44500 | 109000 | 122000 |
| FIFO | tenant-c | long | 30 | 38500 | 125000 | 131000 |
| FIFO | tenant-c | short | 30 | 25000 | 114000 | 123000 |
| ROUND_ROBIN | tenant-a | long | 72 | 87000 | 145000 | 152000 |
| ROUND_ROBIN | tenant-a | short | 72 | 100000 | 147000 | 159000 |
| ROUND_ROBIN | tenant-b | long | 30 | 24000 | 82000 | 83000 |
| ROUND_ROBIN | tenant-b | short | 30 | 36500 | 75000 | 75000 |
| ROUND_ROBIN | tenant-c | long | 30 | 35000 | 77000 | 87000 |
| ROUND_ROBIN | tenant-c | short | 30 | 23000 | 71000 | 76000 |

| Policy | Throughput, jobs/sec | Max queue | Oldest queued age, ms | Rejected | Expired |
| --- | ---: | ---: | ---: | ---: | ---: |
| FIFO | 0.5176 | 71 | 136000 | 0 | 0 |
| ROUND_ROBIN | 0.4599 | 71 | 159000 | 0 | 0 |

## Share of completed work

| Policy | Tenant | Completed | Share |
| --- | --- | ---: | ---: |
| FIFO | tenant-a | 144 | 54.5% |
| FIFO | tenant-b | 60 | 22.7% |
| FIFO | tenant-c | 60 | 22.7% |
| ROUND_ROBIN | tenant-a | 144 | 54.5% |
| ROUND_ROBIN | tenant-b | 60 | 22.7% |
| ROUND_ROBIN | tenant-c | 60 | 22.7% |
