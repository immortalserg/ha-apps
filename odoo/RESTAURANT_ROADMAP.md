# Odoo Community restaurant extensions

## Policy
Use Odoo Community and self-hosted open-source components. No required paid addons, Enterprise, subscriptions or paid integration middleware. Prefer existing Community functionality over duplication. External marketplace commissions, payment processing and partner API access are outside our control; do not require paid API access for core functionality.

## Roadmap
1. Establish persistent custom addon installation and versioning, with CI against Odoo 19.
2. smartrestaurant_core: shared configuration and permissions; SmartRestaurant module discovery and installation.
3. smartrestaurant_delivery: provider interface, menu mapping, order ingestion, idempotency, status transitions, retry queue, audit log and manual delivery orders.
4. Direct provider addons smartrestaurant_uber_eats, smartrestaurant_wolt, smartrestaurant_just_eat: verify official API access and terms before implementing live integrations. No paid intermediary. Use mock providers for CI.
5. Assess Community gaps and implement only missing functionality: smartrestaurant_kds, smartrestaurant_kiosk, smartrestaurant_qr_order, smartrestaurant_order_display, smartrestaurant_signage (Xibo), smartrestaurant_payment, smartrestaurant_recipe.
6. Support own ordering and delivery independently of marketplace access.

All modules must be independently usable in Odoo Community without SmartRestaurant. SmartRestaurant remains an optional management frontend. Store provider credentials securely; verify webhooks and prevent duplicate orders. No live provider integration is claimed until tested with authorized credentials.
