import 'package:flutter/material.dart';

import 'api.dart';
import 'exit_ticket.dart';
import 'format.dart';
import 'order_sheet.dart' show kPortfolios;
import 'theme.dart';

/// Positions grouped by portfolio. One scroll: a section per portfolio that holds positions.
/// A portfolio with no open positions has no section.
class PositionsPage extends StatefulWidget {
  const PositionsPage({super.key, required this.api});
  final Api api;

  @override
  State<PositionsPage> createState() => _PositionsPageState();
}

class _PositionsPageState extends State<PositionsPage> {
  static const _order = kPortfolios;

  /// Every portfolio the backend returned, in a stable order (unknown names last).
  List<String> get _names => [..._order, ..._readouts.keys.where((n) => !_order.contains(n))];
  final Map<String, Map<String, dynamic>> _readouts = {};
  final List<Map<String, dynamic>> _closed = [];
  bool _showClosed = false;
  String? _error;
  bool _loading = true;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    setState(() => _loading = true);
    try {
      final pfs = await widget.api.portfolios();
      final next = <String, Map<String, dynamic>>{};
      final closed = <Map<String, dynamic>>[];
      for (final p in pfs) {
        next[p['name'] as String] = await widget.api.readout(p['id'] as String);
        for (final t in await widget.api.trades(p['id'] as String)) {
          if (t['status'] == 'CLOSED') {
            closed.add({...Map<String, dynamic>.from(t), 'portfolio': p['name']});
          }
        }
      }
      // Newest exit first.
      closed.sort((a, b) =>
          ((b['closed_at_ms'] as int?) ?? 0).compareTo((a['closed_at_ms'] as int?) ?? 0));
      _readouts
        ..clear()
        ..addAll(next);
      _closed
        ..clear()
        ..addAll(closed);
      _error = null;
    } on ApiException catch (e) {
      _error = e.message;
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  /// Exit opens the sell ticket for this position (Limit, Market, Stop-loss, partial quantity).
  /// Exit All Now lives on the ticket, behind its own confirmation.
  Future<void> _exit(Map<String, dynamic> pos) async {
    final symbol = (pos['symbol'] as String?)?.isNotEmpty == true
        ? pos['symbol'] as String
        : (pos['instrument_key'] as String? ?? '—');
    final changed = await Navigator.of(context).push<bool>(MaterialPageRoute(
        fullscreenDialog: true,
        builder: (_) => ExitTicketPage(
              api: widget.api,
              tradeId: pos['trade_id'] as String,
              symbol: symbol,
            )));
    if (changed == true) await _load();
  }

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final sections = <Widget>[];
    for (final name in _names) {
      final r = _readouts[name];
      if (r == null) continue;
      final positions = [for (final p in (r['positions'] as List? ?? const [])) Map<String, dynamic>.from(p as Map)];
      if (positions.isEmpty) continue; // no open positions: no section
      sections.add(_Section(name: name, positions: positions, onExit: _exit));
    }
    final noOpen = !_loading && _error == null && sections.isEmpty;
    final openCount = _readouts.values
        .fold<int>(0, (n, r) => n + ((r['positions'] as List?)?.length ?? 0));

    return RefreshIndicator(
      onRefresh: _load,
      child: ListView(
        padding: const EdgeInsets.fromLTRB(16, 12, 16, 24),
        children: [
          SegmentedButton<bool>(
            showSelectedIcon: false,
            segments: [
              ButtonSegment(value: false, label: Text('Open ($openCount)')),
              ButtonSegment(value: true, label: Text('Closed (${_closed.length})')),
            ],
            selected: {_showClosed},
            onSelectionChanged: (s) => setState(() => _showClosed = s.first),
          ),
          const SizedBox(height: 12),
          if (_error != null)
            Padding(
              padding: const EdgeInsets.only(bottom: 8),
              child: Text(_error!, style: TextStyle(color: scheme.error)),
            ),
          if (_loading && _readouts.isEmpty)
            const Padding(
                padding: EdgeInsets.all(24), child: Center(child: CircularProgressIndicator())),
          if (_showClosed) ...[
            if (!_loading && _closed.isEmpty)
              _emptyState(scheme, 'No closed positions yet.', Icons.history)
            else
              for (final t in _closed) _ClosedCard(trade: t),
          ] else ...[
            if (noOpen) _emptyState(scheme, 'No open positions.', Icons.pie_chart_outline),
            ...sections,
          ],
        ],
      ),
    );
  }

  Widget _emptyState(ColorScheme scheme, String text, IconData icon) => Padding(
        padding: const EdgeInsets.symmetric(vertical: 40),
        child: Column(children: [
          Icon(icon, size: 40, color: scheme.outline),
          const SizedBox(height: 8),
          Text(text, style: TextStyle(color: scheme.onSurfaceVariant)),
        ]),
      );
}

class _Section extends StatelessWidget {
  const _Section({required this.name, required this.positions, required this.onExit});
  final String name;
  final List<Map<String, dynamic>> positions;
  final void Function(Map<String, dynamic> pos) onExit;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final tt = Theme.of(context).textTheme;
    final color = Brand.portfolio(name);
    return Padding(
      padding: const EdgeInsets.only(bottom: 20),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(children: [
            Container(
                width: 4,
                height: 18,
                decoration: BoxDecoration(color: color, borderRadius: BorderRadius.circular(2))),
            const SizedBox(width: 8),
            Text(name, style: tt.titleMedium?.copyWith(fontWeight: FontWeight.w700)),
            const Spacer(),
            TagChip(
                label: '${positions.length} ${positions.length == 1 ? 'position' : 'positions'}',
                color: color),
          ]),
          const SizedBox(height: 10),
          for (final p in positions)
            _PositionCard(pos: p, color: color, scheme: scheme, onExit: () => onExit(p)),
        ],
      ),
    );
  }
}

class _PositionCard extends StatelessWidget {
  const _PositionCard({required this.pos, required this.color, required this.scheme, required this.onExit});
  final Map<String, dynamic> pos;
  final Color color;
  final ColorScheme scheme;
  final VoidCallback onExit;

  @override
  Widget build(BuildContext context) {
    final tt = Theme.of(context).textTheme;
    final symbol = (pos['symbol'] as String?)?.isNotEmpty == true
        ? pos['symbol'] as String
        : (pos['instrument_key'] as String? ?? '—');
    final qty = pos['qty'];
    final hasStop = pos['stop'] != null;
    const tabular = [FontFeature.tabularFigures()];

    return Card(
      margin: const EdgeInsets.only(bottom: 10),
      clipBehavior: Clip.antiAlias,
      child: IntrinsicHeight(
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Container(width: 4, color: color),
            Expanded(
              child: Padding(
                padding: const EdgeInsets.fromLTRB(14, 12, 14, 12),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Row(children: [
                      Expanded(
                        child: Text(symbol,
                            style: tt.titleMedium?.copyWith(fontWeight: FontWeight.w700)),
                      ),
                      TagChip(label: 'Qty $qty', color: scheme.primary),
                    ]),
                    const SizedBox(height: 12),
                    Row(children: [
                      _Metric(label: 'Avg cost', value: _money(pos['avg_cost'] as String?), tabular: tabular),
                      _Metric(label: 'Mark', value: _money(pos['mark'] as String?), tabular: tabular),
                      _Metric(
                          label: 'Stop',
                          value: hasStop ? _money(pos['stop'] as String?) : 'None',
                          tabular: tabular,
                          color: hasStop ? Brand.sell : scheme.outline),
                      _Metric(
                          label: 'Risk', value: _money(pos['planned_risk'] as String?), tabular: tabular),
                    ]),
                    const SizedBox(height: 10),
                    Align(
                      alignment: Alignment.centerRight,
                      child: OutlinedButton.icon(
                        onPressed: onExit,
                        icon: const Icon(Icons.logout, size: 16),
                        label: const Text('Exit'),
                        style: OutlinedButton.styleFrom(foregroundColor: scheme.error),
                      ),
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

/// One closed trade: exit date, exit method, realised P&L, holding period.
class _ClosedCard extends StatelessWidget {
  const _ClosedCard({required this.trade});
  final Map<String, dynamic> trade;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final tt = Theme.of(context).textTheme;
    final portfolio = (trade['portfolio'] as String?) ?? '';
    final color = Brand.portfolio(portfolio);
    final symbol = (trade['symbol'] as String?)?.isNotEmpty == true
        ? trade['symbol'] as String
        : (trade['instrument_key'] as String? ?? '—');
    final closedMs = trade['closed_at_ms'] as int?;
    final openedMs = trade['opened_at_ms'] as int?;
    final pnl = double.tryParse('${trade['realised_net'] ?? 0}') ?? 0;
    final pnlColor = pnl > 0 ? Brand.buy : (pnl < 0 ? Brand.sell : scheme.outline);
    final exitHow = trade['exit_how'] as String?;
    const tabular = [FontFeature.tabularFigures()];

    return Card(
      margin: const EdgeInsets.only(bottom: 10),
      clipBehavior: Clip.antiAlias,
      child: IntrinsicHeight(
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Container(width: 4, color: color),
            Expanded(
              child: Padding(
                padding: const EdgeInsets.fromLTRB(14, 12, 14, 12),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Row(children: [
                      Expanded(
                        child: Text(symbol,
                            style: tt.titleMedium?.copyWith(fontWeight: FontWeight.w700)),
                      ),
                      TagChip(label: 'Exited ${_dateLabel(closedMs)}', color: scheme.primary),
                    ]),
                    const SizedBox(height: 8),
                    Wrap(spacing: 6, runSpacing: 6, children: [
                      TagChip(label: portfolio, color: color),
                      if (exitHow == 'STOP')
                        TagChip(label: 'Stop hit', color: Brand.sell)
                      else if (exitHow == 'MANUAL')
                        TagChip(label: 'Manual exit', color: scheme.primary),
                      if (openedMs != null && closedMs != null)
                        TagChip(label: 'Held ${_holdLabel(openedMs, closedMs)}', color: scheme.outline),
                    ]),
                    const SizedBox(height: 12),
                    Row(children: [
                      _Metric(
                          label: 'Gross',
                          value: signedInr(trade['realised_gross']),
                          tabular: tabular),
                      _Metric(
                          label: 'Charges',
                          value: inr(trade['charges']),
                          tabular: tabular),
                      _Metric(
                          label: 'Net',
                          value: signedInr(trade['realised_net']),
                          tabular: tabular,
                          color: pnlColor),
                    ]),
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

const _months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

/// Dates shown in IST (UTC+5:30), the trading calendar.
DateTime _ist(int ms) =>
    DateTime.fromMillisecondsSinceEpoch(ms, isUtc: true).add(const Duration(hours: 5, minutes: 30));

String _dateLabel(int? ms) {
  if (ms == null) return '—';
  final d = _ist(ms);
  return '${d.day} ${_months[d.month - 1]} ${d.year}';
}

String _holdLabel(int openedMs, int closedMs) {
  final days = _ist(closedMs).difference(_ist(openedMs)).inDays;
  if (days == 0) return 'same day';
  return days == 1 ? '1 day' : '$days days';
}

class _Metric extends StatelessWidget {
  const _Metric({required this.label, required this.value, required this.tabular, this.color});
  final String label;
  final String value;
  final List<FontFeature> tabular;
  final Color? color;

  @override
  Widget build(BuildContext context) {
    final tt = Theme.of(context).textTheme;
    return Expanded(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(label, style: tt.labelSmall),
          const SizedBox(height: 2),
          Text(value,
              style: tt.bodyMedium?.copyWith(
                  fontFeatures: tabular, color: color, fontWeight: FontWeight.w600)),
        ],
      ),
    );
  }
}

String _money(String? v) {
  if (v == null) return '—';
  final d = double.tryParse(v);
  return d == null ? v : d.toStringAsFixed(2);
}
