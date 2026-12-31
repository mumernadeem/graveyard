# Which famous outages could a check like this have stopped?

Fewer than you may think. We read six public reports and asked one question: would
a rule that Graveyard can check have stopped *exactly this*?

| Outage | Cause in short | Could Graveyard have stopped it? |
|---|---|---|
| [Knight Capital 2012](https://www.sec.gov/litigation/admin/2013/34-70694.pdf) | New code reached only 7 of 8 servers. The old server used an old function again. | **Partly.** Not with a built-in rule. A `custom_command` that compares the version on every server could have, if it runs after the last copy and before the new function is used. |
| [GitLab 2017](https://about.gitlab.com/blog/2017/02/01/gitlab-dot-com-database-incident/) | A person deleted the wrong database folder by hand. | **No.** It was not a deploy. |
| [AWS S3 2017](https://aws.amazon.com/message/41926/) | A command by hand removed too many servers. | **No.** It was not a deploy. |
| [Cloudflare 2019](https://blog.cloudflare.com/details-of-the-cloudflare-outage-on-july-2-2019/) | A new search pattern used all the CPU. The tests passed, because nothing measured CPU time. | **Partly.** Only with a `custom_command` that measures CPU time. A higher test pass rate changes nothing. |
| [Facebook 2021](https://engineering.fb.com/2021/10/05/networking-traffic/outage-details/) | A maintenance command cut the network between the data centres. | **No.** It was not a deploy. |
| [Atlassian 2022](https://www.atlassian.com/engineering/post-incident-review-april-2022-outage) | A script got the wrong list of IDs and deleted customer sites. | **Partly.** Only if the script runs through a pipeline with a check of the list. |

## What this teaches about writing rules

1. Start with the root cause, not with a rule that is easy to write. "No deploys on
   Friday" does not repair a wrong cache key.
2. Ask: with this rule in place, would the same change have been stopped? If not,
   leave it out.
3. The built-in rules cover common settings. For everything special, write a small
   test and run it with `custom_command`. That is often the best rule of all.
4. Some incidents need no deploy rule. Write that down too.

## An example with a test of its own

```graveyard
- type: custom_command
  name: Every server runs the same version
  run: python scripts/compare_versions.py
```
