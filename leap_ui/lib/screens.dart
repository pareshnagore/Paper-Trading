import 'package:flutter/material.dart';
import 'api.dart';

class ErrorBanner extends StatelessWidget {
  const ErrorBanner(this.message, {super.key});
  final String message;

  @override
  Widget build(BuildContext context) => Padding(
        padding: const EdgeInsets.all(12),
        child: Text(message, style: TextStyle(color: Theme.of(context).colorScheme.error)),
      );
}

// ---------- Alerts ----------

class AlertsPage extends StatefulWidget {
  const AlertsPage({super.key, required this.api});
  final Api api;

  @override
  State<AlertsPage> createState() => _AlertsPageState();
}

class _AlertsPageState extends State<AlertsPage> {
  Map<String, dynamic>? _alerts;
  String? _error;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      _alerts = await widget.api.alerts();
      _error = null;
    } on ApiException catch (e) {
      _error = e.message;
    }
    if (mounted) setState(() {});
  }

  @override
  Widget build(BuildContext context) {
    final a = _alerts;
    return RefreshIndicator(
      onRefresh: _load,
      child: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          if (_error != null) ErrorBanner(_error!),
          if (a == null && _error == null)
            const Padding(padding: EdgeInsets.all(24), child: Center(child: CircularProgressIndicator())),
          if (a != null) ...[
            _section('Open position with no stop', a['unprotected_positions'] as List,
                (r) => '${_name(r)}  holding ${r['open_qty']} shares  — no stop set'),
            _section('Exit order expired at 15:30, position unprotected', a['expired_exits'] as List,
                (r) => '${_name(r)}  ${r['unfilled_qty']} of ${r['qty']} unfilled'
                    '  (${r['origin']})  holding ${r['open_qty']}'),
            _section('Stop triggered, no bid book (no exit placed)', a['no_book_exits'] as List,
                (r) => '${_name(r)}  ${r['sl_kind']}  filled ${r['filled_qty']}/${r['qty']}'),
            _section('Daily stop waiting for official close', a['pending_eod_confirmation'] as List,
                (r) => '${_name(r)}  ${r['eod_pending_date'] ?? ''}'),
            _section('Exit partly filled (remainder cancelled)', a['unfilled_remainders'] as List,
                (r) => '${_name(r)}  ${r['side']} ${r['qty']} filled ${r['filled_qty']}'
                    '  ${r['reason'] ?? ''}'),
            _section('Order not being processed', a['matcher_failures'] as List,
                (r) => '${_name(r)}  ${r['error'] ?? ''}  (${r['count']}x)'),
            if (_empty(a))
              const Padding(
                padding: EdgeInsets.symmetric(vertical: 16),
                child: Text('Nothing needs attention.'),
              ),
          ],
        ],
      ),
    );
  }

  static bool _empty(Map<String, dynamic> a) => [
        'unprotected_positions',
        'expired_exits',
        'no_book_exits',
        'pending_eod_confirmation',
        'unfilled_remainders',
        'matcher_failures',
      ].every((k) => (a[k] as List? ?? const []).isEmpty);

  /// The symbol the backend attaches to every row. Falls back to the id only if it is missing,
  /// so an unlabelled alert is still identifiable instead of blank.
  static String _name(Map<String, dynamic> r) {
    final s = r['symbol'] as String?;
    if (s != null && s.isNotEmpty) return s;
    final key = r['instrument_key'] as String?;
    return key == null || key.isEmpty ? '${r['trade_id'] ?? r['order_id'] ?? '—'}' : key;
  }

  Widget _section(String title, List items, String Function(Map<String, dynamic>) line) {
    if (items.isEmpty) return const SizedBox.shrink();
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Padding(
          padding: const EdgeInsets.only(top: 12, bottom: 4),
          child: Text(title, style: Theme.of(context).textTheme.titleSmall),
        ),
        for (final raw in items)
          Card(child: ListTile(title: Text(line(Map<String, dynamic>.from(raw as Map))))),
      ],
    );
  }
}
