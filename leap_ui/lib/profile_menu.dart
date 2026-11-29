import 'package:flutter/material.dart';

import 'api.dart';
import 'screens.dart';
import 'screens_more.dart';

/// Avatar button for the top-left of each main tab. Opens the profile menu: the secondary
/// screens that are not in the bottom bar (Journal, Analytics, Alerts, Session).
class ProfileAvatar extends StatelessWidget {
  const ProfileAvatar({super.key, required this.api});
  final Api api;

  @override
  Widget build(BuildContext context) {
    return IconButton(
      tooltip: 'Menu',
      icon: const CircleAvatar(radius: 14, child: Icon(Icons.person, size: 18)),
      onPressed: () => showModalBottomSheet<void>(
        context: context,
        showDragHandle: true,
        builder: (sheetContext) => _ProfileMenuSheet(api: api),
      ),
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
            leading: const Icon(Icons.book_outlined),
            title: const Text('Journal'),
            onTap: () => _open(context, 'Journal', JournalPage(api: api)),
          ),
          ListTile(
            leading: const Icon(Icons.query_stats),
            title: const Text('Analytics'),
            onTap: () => _open(context, 'Analytics', AnalyticsPage(api: api)),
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
