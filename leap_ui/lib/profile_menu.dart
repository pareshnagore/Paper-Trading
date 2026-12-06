import 'package:flutter/material.dart';

import 'api.dart';
import 'screens.dart';
import 'screens_more.dart';

/// Avatar button for the top-left of each main tab. Opens the profile menu: the secondary screens
/// that are not in the bottom bar (Trade log, Ledger, Alerts, Session). The avatar carries a badge
/// with the number of items in alerts, so an outstanding item shows without opening the menu.
class ProfileAvatar extends StatefulWidget {
  const ProfileAvatar({super.key, required this.api});
  final Api api;

  @override
  State<ProfileAvatar> createState() => _ProfileAvatarState();
}

class _ProfileAvatarState extends State<ProfileAvatar> {
  int _alertCount = 0;

  @override
  void initState() {
    super.initState();
    _refreshBadge();
  }

  Future<void> _refreshBadge() async {
    try {
      final a = await widget.api.alerts();
      var n = 0;
      for (final v in a.values) {
        if (v is List) n += v.length;
      }
      if (mounted) setState(() => _alertCount = n);
    } on ApiException {
      // A badge is a hint: a failed fetch leaves it as it was.
    }
  }

  Future<void> _open() async {
    await showModalBottomSheet<void>(
      context: context,
      showDragHandle: true,
      builder: (sheetContext) => _ProfileMenuSheet(api: widget.api),
    );
    await _refreshBadge();
  }

  @override
  Widget build(BuildContext context) {
    return IconButton(
      tooltip: 'Menu',
      icon: Badge(
        isLabelVisible: _alertCount > 0,
        label: Text('$_alertCount'),
        child: const CircleAvatar(radius: 14, child: Icon(Icons.person, size: 18)),
      ),
      onPressed: _open,
    );
  }
}

class _ProfileMenuSheet extends StatelessWidget {
  const _ProfileMenuSheet({required this.api});
  final Api api;

  void _open(BuildContext context, String title, Widget page) {
    Navigator.of(context).pop(); // close the sheet first
    Navigator.of(context).push(MaterialPageRoute(
        builder: (_) => Scaffold(
              appBar: AppBar(title: Text(title)),
              body: SafeArea(child: page),
            )));
  }

  @override
  Widget build(BuildContext context) {
    return SafeArea(
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          ListTile(
            leading: const Icon(Icons.receipt_long_outlined),
            title: const Text('Trade log'),
            onTap: () => _open(context, 'Trade log', TradeLogPage(api: api)),
          ),
          ListTile(
            leading: const Icon(Icons.account_balance_wallet_outlined),
            title: const Text('Ledger'),
            onTap: () => _open(context, 'Ledger', LedgerPage(api: api)),
          ),
          ListTile(
            leading: const Icon(Icons.notifications_outlined),
            title: const Text('Alerts'),
            onTap: () => _open(context, 'Alerts', AlertsPage(api: api)),
          ),
          ListTile(
            leading: const Icon(Icons.key),
            title: const Text('Session (Upstox token)'),
            onTap: () => _open(context, 'Session', SessionPage(api: api)),
          ),
          const SizedBox(height: 8),
        ],
      ),
    );
  }
}
