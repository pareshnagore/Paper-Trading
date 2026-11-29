import 'package:flutter/material.dart';

import 'api.dart';
import 'orders_page.dart';
import 'portfolios_page.dart';
import 'positions_page.dart';
import 'profile_menu.dart';
import 'watchlist_page.dart';

/// Bottom-bar shell modelled on the broker apps reviewed (Upstox, Dhan). The watchlist is the
/// landing tab; orders, positions and portfolios are one tap away. The profile avatar (top-left)
/// opens the menu with Journal, Analytics, Alerts and Session.
class AppShell extends StatefulWidget {
  const AppShell({super.key, required this.api});
  final Api api;

  @override
  State<AppShell> createState() => _AppShellState();
}

class _AppShellState extends State<AppShell> {
  int _index = 0;

  static const _titles = ['Watchlist', 'Orders', 'Positions', 'Portfolios'];

  @override
  Widget build(BuildContext context) {
    final pages = <Widget>[
      WatchlistPage(api: widget.api),
      OrdersPage(api: widget.api),
      PositionsPage(api: widget.api),
      PortfoliosPage(api: widget.api),
    ];
    return Scaffold(
      appBar: AppBar(
        leading: Padding(
          padding: const EdgeInsets.only(left: 8),
          child: ProfileAvatar(api: widget.api),
        ),
        leadingWidth: 56,
        title: Text(_titles[_index]),
      ),
      body: SafeArea(top: false, child: pages[_index]),
      bottomNavigationBar: NavigationBar(
        selectedIndex: _index,
        onDestinationSelected: (i) => setState(() => _index = i),
        destinations: const [
          NavigationDestination(icon: Icon(Icons.visibility), label: 'Watchlist'),
          NavigationDestination(icon: Icon(Icons.list_alt), label: 'Orders'),
          NavigationDestination(icon: Icon(Icons.pie_chart), label: 'Positions'),
          NavigationDestination(icon: Icon(Icons.account_balance_wallet), label: 'Portfolios'),
        ],
      ),
    );
  }
}
