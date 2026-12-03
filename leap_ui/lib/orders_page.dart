import 'package:flutter/material.dart';

import 'api.dart';
import 'exit_ticket.dart';
import 'order_sheet.dart';
import 'theme.dart';

/// Orders with three tabs: Open (active), Filled, and Cancelled (cancelled, rejected, expired).
///
/// Filled cards show the average fill price at the top right and the fill date below.
/// Edit reopens the full order screen while the order is unfilled; Cancel is available on
/// active orders.
class OrdersPage extends StatefulWidget {
  const OrdersPage({super.key, required this.api});
  final Api api;

  @override
  State<OrdersPage> createState() => _OrdersPageState();
}

const _openStatuses = {'PENDING', 'PARTIALLY_FILLED', 'WAITING_TRIGGER'};

class _OrdersPageState extends State<OrdersPage> with SingleTickerProviderStateMixin {
  late final TabController _tabs = TabController(length: 3, vsync: this);
  List<Map<String, dynamic>> _orders = [];
  String? _error;
  bool _loading = true;

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    _tabs.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    setState(() => _loading = true);
    try {
      final pfs = await widget.api.portfolios();
      final all = <Map<String, dynamic>>[];
      for (final p in pfs) {
        final rows = await widget.api.orders(portfolioId: p['id'] as String);
        for (final o in rows) {
          all.add({...o, 'portfolio': o['portfolio'] ?? p['name']});
        }
      }
      // The list has no fill prices. Fetch each filled order's executions for its average.
      await Future.wait([
        for (final o in all)
          if (o['status'] == 'FILLED')
            () async {
              try {
                final d = await widget.api.orderDetail(o['id'] as String);
                o['avg_fill_price'] = _avgFillPrice(d['fills'] as List?);
              } catch (_) {
                // Leave it unset: the card falls back to the status label.
              }
            }(),
      ]);
      all.sort((a, b) => (b['created_at_ms'] as int).compareTo(a['created_at_ms'] as int));
      _orders = all;
      _error = null;
    } on ApiException catch (e) {
      _error = e.message;
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  /// Average fill price over all executions, weighted by quantity. One fill is shown exactly
  /// as the backend sent it; several fills are averaged and shown to 2 decimals.
  static String? _avgFillPrice(List? fills) {
    if (fills == null || fills.isEmpty) return null;
    if (fills.length == 1) return '${(fills.first as Map)['price']}';
    var cost = 0.0;
    var qty = 0;
    for (final f in fills) {
      final m = f as Map;
      final q = m['qty'] as int;
      cost += double.parse('${m['price']}') * q;
      qty += q;
    }
    return qty == 0 ? null : (cost / qty).toStringAsFixed(2);
  }

  List<Map<String, dynamic>> get _open =>
      [for (final o in _orders) if (_openStatuses.contains(o['status'])) o];

  /// Filled orders, newest fill first. Sorted by fill time (the time shown on the card),
  /// not placement time; falls back to placement time if no execution timestamp exists.
  List<Map<String, dynamic>> get _filled {
    final list = [for (final o in _orders) if (o['status'] == 'FILLED') o];
    int fillMs(Map<String, dynamic> o) =>
        (o['filled_at_ms'] as int?) ?? (o['created_at_ms'] as int);
    list.sort((a, b) => fillMs(b).compareTo(fillMs(a)));
    return list;
  }

  List<Map<String, dynamic>> get _cancelled => [
        for (final o in _orders)
          if (!_openStatuses.contains(o['status']) && o['status'] != 'FILLED') o
      ];

  bool _editable(Map<String, dynamic> o) {
    final status = o['status'];
    if (o['side'] == 'SELL') {
      // Sells: unfilled waiting/pending, or partly filled (quantity only; the ticket enforces it).
      return status == 'WAITING_TRIGGER' || status == 'PENDING' || status == 'PARTIALLY_FILLED';
    }
    // Buys: unfilled, whether resting as a limit or waiting on a trigger (Limit <-> Trigger edit).
    return (status == 'PENDING' || status == 'WAITING_TRIGGER') && (o['filled_qty'] as int) == 0;
  }

  Future<void> _cancel(String orderId) async {
    try {
      await widget.api.cancelOrder(orderId);
      await _load();
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = 'Cancel failed: ${e.message}');
    }
  }

  Future<void> _edit(Map<String, dynamic> o) async {
    if (o['side'] == 'SELL') {
      // Sells edit on the sell ticket: quantity, type (Limit/Market/Stop-loss), trigger, validity.
      final changed = await Navigator.of(context).push<bool>(MaterialPageRoute(
          fullscreenDialog: true,
          builder: (_) => ExitTicketPage(
                api: widget.api,
                tradeId: o['trade_id'] as String,
                symbol: (o['symbol'] as String?) ?? '',
                editOrder: o,
              )));
      if (changed == true) await _load();
      return;
    }
    final changed = await Navigator.of(context).push<bool>(MaterialPageRoute(
        fullscreenDialog: true,
        builder: (_) => OrderSheet(
              api: widget.api,
              symbol: (o['symbol'] as String?) ?? '',
              portfolio: (o['portfolio'] as String?) ?? 'Momentum',
              editOrder: o,
            )));
    if (changed == true) await _load();
  }

  @override
  Widget build(BuildContext context) {
    final open = _open;
    final filled = _filled;
    final cancelled = _cancelled;
    return Column(
      children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(16, 8, 16, 8),
          child: _SegmentTabs(
            controller: _tabs,
            labels: [
              'Open (${open.length})',
              'Filled (${filled.length})',
              'Cancelled (${cancelled.length})',
            ],
          ),
        ),
        if (_error != null)
          Padding(
            padding: const EdgeInsets.symmetric(horizontal: 16),
            child: Text(_error!,
                style: TextStyle(color: Theme.of(context).colorScheme.error)),
          ),
        Expanded(
          child: TabBarView(
            controller: _tabs,
            children: [
              _OrderList(
                orders: open,
                emptyText: 'No open orders.',
                loading: _loading,
                onRefresh: _load,
                canEdit: _editable,
                canCancel: (_) => true,
                onEdit: _edit,
                onCancel: _cancel,
              ),
              _OrderList(
                orders: filled,
                emptyText: 'No filled orders yet.',
                loading: _loading,
                onRefresh: _load,
                canEdit: (_) => false,
                canCancel: (_) => false,
                onEdit: _edit,
                onCancel: _cancel,
                showFillDate: true,
              ),
              _OrderList(
                orders: cancelled,
                emptyText: 'No cancelled or rejected orders.',
                loading: _loading,
                onRefresh: _load,
                canEdit: (_) => false,
                canCancel: (_) => false,
                onEdit: _edit,
                onCancel: _cancel,
              ),
            ],
          ),
        ),
      ],
    );
  }
}

/// Segmented tab row. Each segment is a tap target that switches the tab.
class _SegmentTabs extends StatelessWidget {
  const _SegmentTabs({required this.controller, required this.labels});
  final TabController controller;
  final List<String> labels;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return AnimatedBuilder(
      animation: controller,
      builder: (context, _) => Container(
        padding: const EdgeInsets.all(4),
        decoration: BoxDecoration(
          color: scheme.surfaceContainerHighest,
          borderRadius: BorderRadius.circular(12),
        ),
        child: Row(
          children: [
            for (var i = 0; i < labels.length; i++)
              Expanded(
                child: GestureDetector(
                  onTap: () => controller.animateTo(i),
                  child: AnimatedContainer(
                    duration: const Duration(milliseconds: 180),
                    padding: const EdgeInsets.symmetric(vertical: 9),
                    decoration: BoxDecoration(
                      color: controller.index == i ? scheme.surface : Colors.transparent,
                      borderRadius: BorderRadius.circular(9),
                      boxShadow: controller.index == i
                          ? [BoxShadow(color: Colors.black.withValues(alpha: 0.06), blurRadius: 4)]
                          : null,
                    ),
                    child: Text(
                      labels[i],
                      textAlign: TextAlign.center,
                      style: TextStyle(
                        fontSize: 13,
                        fontWeight: controller.index == i ? FontWeight.w700 : FontWeight.w500,
                        color: controller.index == i ? scheme.onSurface : scheme.onSurfaceVariant,
                      ),
                    ),
                  ),
                ),
              ),
          ],
        ),
      ),
    );
  }
}

class _OrderList extends StatelessWidget {
  const _OrderList({
    required this.orders,
    required this.emptyText,
    required this.loading,
    required this.onRefresh,
    required this.canEdit,
    required this.canCancel,
    required this.onEdit,
    required this.onCancel,
    this.showFillDate = false,
  });

  final List<Map<String, dynamic>> orders;
  final String emptyText;
  final bool loading;
  final Future<void> Function() onRefresh;
  final bool Function(Map<String, dynamic>) canEdit;
  final bool Function(Map<String, dynamic>) canCancel;
  final void Function(Map<String, dynamic>) onEdit;
  final void Function(String) onCancel;
  final bool showFillDate;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return RefreshIndicator(
      onRefresh: onRefresh,
      child: ListView(
        padding: const EdgeInsets.fromLTRB(16, 4, 16, 24),
        children: [
          if (loading && orders.isEmpty)
            const Padding(
                padding: EdgeInsets.all(24),
                child: Center(child: CircularProgressIndicator())),
          if (!loading && orders.isEmpty)
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 32),
              child: Center(
                child: Text(emptyText, style: TextStyle(color: scheme.onSurfaceVariant)),
              ),
            ),
          for (final o in orders)
            _OrderCard(
              order: o,
              canEdit: canEdit(o),
              canCancel: canCancel(o),
              onEdit: () => onEdit(o),
              onCancel: () => onCancel(o['id'] as String),
              showFillDate: showFillDate,
            ),
        ],
      ),
    );
  }
}

class _OrderCard extends StatelessWidget {
  const _OrderCard({
    required this.order,
    required this.canEdit,
    required this.canCancel,
    required this.onEdit,
    required this.onCancel,
    required this.showFillDate,
  });

  final Map<String, dynamic> order;
  final bool canEdit;
  final bool canCancel;
  final VoidCallback onEdit;
  final VoidCallback onCancel;
  final bool showFillDate;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final tt = Theme.of(context).textTheme;
    final o = order;
    final side = o['side'] as String? ?? '';
    final isBuy = side == 'BUY';
    final sideColor = isBuy ? Brand.buy : Brand.sell;
    final symbol = (o['symbol'] as String?)?.isNotEmpty == true ? o['symbol'] as String : '—';
    final portfolio = o['portfolio'] as String? ?? '';
    final status = o['status'] as String? ?? '';
    final validity = o['validity'] as String? ?? '';
    final filled = o['filled_qty'] ?? 0;
    final qty = o['qty'] ?? 0;
    final orderType = o['order_type'] as String? ?? '';
    final trigger = o['trigger_price'] as String?;
    final slKind = o['sl_kind'] as String?;
    final typeLabel = slKind != null
        ? 'Stop-loss'
        : (trigger != null ? 'Trigger' : (orderType == 'MARKET' ? 'Market' : 'Limit'));
    final slRule = switch (slKind) {
      'INTRADAY_HARD' => 'Instant',
      'CANDLE15_CLOSE' => '15-min close',
      'DAILY_CLOSE' => 'EOD close',
      _ => null,
    };
    final priceText = o['limit_price'] != null ? '₹${o['limit_price']}' : 'Market';
    final reason = o['reason'] as String?;
    final filledAt = o['filled_at_ms'] as int?;

    return Card(
      margin: const EdgeInsets.only(bottom: 12),
      clipBehavior: Clip.antiAlias,
      child: IntrinsicHeight(
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Container(width: 4, color: sideColor),
            Expanded(
              child: Padding(
                padding: const EdgeInsets.fromLTRB(14, 12, 12, 8),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Row(
                      children: [
                        Expanded(
                          child: Text(symbol,
                              style: tt.titleMedium?.copyWith(fontWeight: FontWeight.w700)),
                        ),
                        if (status == 'FILLED' && o['avg_fill_price'] != null)
                          TagChip(
                            label: '₹${o['avg_fill_price']}',
                            color: sideColor,
                          )
                        else
                          StatusChip(status: status),
                      ],
                    ),
                    const SizedBox(height: 6),
                    Text(
                      '${isBuy ? 'Buy' : 'Sell'} · $typeLabel · Qty $qty · $priceText',
                      style: tt.bodyMedium,
                    ),
                    if (trigger != null)
                      Padding(
                        padding: const EdgeInsets.only(top: 2),
                        child: Text(
                            slRule == null ? 'Trigger ₹$trigger' : 'Trigger ₹$trigger · $slRule',
                            style: tt.bodySmall),
                      ),
                    const SizedBox(height: 8),
                    Wrap(
                      spacing: 6,
                      runSpacing: 6,
                      children: [
                        TagChip(label: portfolio, color: Brand.portfolio(portfolio)),
                        TagChip(
                          label: validity == 'DAY' ? 'Day' : 'GTC',
                          color: validity == 'DAY' ? Brand.day : Brand.gtc,
                        ),
                        if (showFillDate && filledAt != null)
                          TagChip(
                            label: 'Filled ${fmtDateTime(filledAt)}',
                            color: Brand.buy,
                            icon: Icons.check_circle,
                          )
                        else
                          TagChip(
                            label: 'Filled $filled/$qty',
                            color: filled > 0 ? Brand.buy : scheme.outline,
                          ),
                      ],
                    ),
                    if (reason != null)
                      Padding(
                        padding: const EdgeInsets.only(top: 6),
                        child: Text(reason.replaceAll('_', ' ').toLowerCase(),
                            style: TextStyle(color: scheme.error, fontSize: 12)),
                      ),
                    if (canEdit || canCancel)
                      Row(
                        mainAxisAlignment: MainAxisAlignment.end,
                        children: [
                          if (canEdit)
                            TextButton.icon(
                                onPressed: onEdit,
                                icon: const Icon(Icons.edit_outlined, size: 18),
                                label: const Text('Edit')),
                          if (canCancel)
                            TextButton.icon(
                                onPressed: onCancel,
                                icon: const Icon(Icons.close, size: 18),
                                label: const Text('Cancel'),
                                style: TextButton.styleFrom(foregroundColor: scheme.error)),
                        ],
                      ),
                  ],
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }
}
