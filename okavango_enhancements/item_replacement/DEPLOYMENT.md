# Okavango Item Replacement

## Scope

Initial deployment is for Okavango Foods Limited.
The original customer invoice and billing remain unchanged.
Stores accounts for replacement stock and Customer Care
or an authorised dispatch user confirms handover.

Do not transfer clone transactions, test users, site
configuration, database backups or unrelated developments.

## Deployment

Deploy during a controlled maintenance window with a verified
backup and a hosting administrator available.

After the application source is installed, provision the
dedicated replacement roles before model migration:

    bench --site SITE execute okavango_enhancements.item_replacement.install.prepare_roles

Synchronise application models through the approved migration
procedure, then run the read-only compatibility check:

    bench --site SITE execute okavango_enhancements.item_replacement.install.preflight

Resolve any reported conflicts before installing:

    bench --site SITE execute okavango_enhancements.item_replacement.install.install

Clear the relevant application caches and restart the required
services through the hosting provider.

The installer creates only the replacement-specific fields,
roles and Client Scripts. It preserves existing compatible
configuration and refuses conflicting configuration.

Schema changes may not be transactionally reversible.
Use the verified deployment backup and an approved rollback
procedure if installation fails.

The installer does not assign roles to individual users.
Verify active employees, existing departmental roles and
company permissions before granting replacement roles.

The database master switch remains OFF. OFL may only be
activated following compatibility validation and approval.
OCL remains disabled.

The retired Replacement Finance role must not be activated.

Complex replacements and fiscal exceptions are outside the
initial supported workflow.

The installation commands are explicit and are not registered
as automatic migration hooks.
