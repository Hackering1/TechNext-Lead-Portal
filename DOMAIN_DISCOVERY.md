# On-demand company website discovery

Click Find contact on a lead missing a domain. The backend makes at most one
Brave request and returns up to three unverified domain suggestions using
organization-name and hostname evidence. Review the official website, enter
the domain in the existing field, save, and retry the contact lookup.

This initial implementation deliberately does not overwrite identity fields,
fetch arbitrary sites, send mail, or spend Apollo credits on unconfirmed
domains. Existing domains continue through the existing Apollo workflow.
No new environment variables, dependencies, migrations or frontend build.

Run: python -m unittest -v backend_test openai_test postgres_adapter_test

Keep staging and dry run enabled. RSS discovery and scheduled scanning are
separate features. Search results do not verify ownership or tender validity.
