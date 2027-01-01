import 'dart:async';

import 'package:flutter/material.dart';

import 'api.dart';
import 'chart_page.dart';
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

/// Group collapse state, kept for the session because the shell rebuilds this page on every tab
/// change. Open groups start expanded; closed groups start collapsed, since they only accumulate.
class _Collapse {
  static final Map<String, bool> open = {};
  static final Map<String, bool> closed = {};
}

/// Whether Closed was the Positions tab last open, kept for the life of the app process like the
/// watchlist tab: leaving the screen and coming back restores it; a cold start opens on Open.
bool kShowClosedPositions = false;

class _PositionsPageState extends State<PositionsPage>
    with WidgetsBindingObserver {
  static const _order = kPortfolios;

  /// The Open tab re-prices itself while it is on screen: a running P&L that only moved on a pull
  /// would read as a stale number. On this page only; nothing runs in the background.
  static const _refreshEvery = Duration(seconds: 15);

  /// Every portfolio the backend returned, in a stable order (unknown names last).
  List<String> get _names => [
    ..._order,
    ..._readouts.keys.where((n) => !_order.contains(n)),
  ];
  final Map<String, Map<String, dynamic>> _readouts = {};
  final List<Map<String, dynamic>> _closed = [];
  Timer? _timer;
  bool _inFlight = false;
  bool _showClosed = kShowClosedPositions;
  String? _error;
  bool _loading = true;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _load();
    _syncTimer();
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _timer?.cancel();
    super.dispose();
  }

  /// The timer stops in the background: no polling nobody can see.
  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) {
      _syncTimer();
    } else {
      _timer?.cancel();
    }
  }

  void _syncTimer() {
    _timer?.cancel();
    if (_showClosed ||
        WidgetsBinding.instance.lifecycleState == AppLifecycleState.paused) {
      return;
    }
    _timer = Timer.periodic(_refreshEvery, (_) => _load(withClosed: false));
  }

  /// `withClosed: false` skips the per-portfolio trade fetches, which only the Closed tab shows.
  Future<void> _load({bool withClosed = true}) async {
    if (_inFlight) return;
    _inFlight = true;
    setState(() => _loading = true);
    try {
      final pfs = await widget.api.portfolios();
      final next = <String, Map<String, dynamic>>{};
      final closed = <Map<String, dynamic>>[];
      for (final p in pfs) {
        next[p['name'] as String] = await widget.api.readout(p['id'] as String);
        if (!withClosed) continue;
        for (final t in await widget.api.trades(p['id'] as String)) {
          if (t['status'] == 'CLOSED') {
            closed.add({
              ...Map<String, dynamic>.from(t),
              'portfolio': p['name'],
            });
          }
        }
      }
      if (withClosed) {
        // Newest exit first. Grouping by portfolio happens in build and keeps this order.
        closed.sort(
          (a, b) => ((b['closed_at_ms'] as int?) ?? 0).compareTo(
            (a['closed_at_ms'] as int?) ?? 0,
          ),
        );
        _closed
          ..clear()
          ..addAll(closed);
      }
      _readouts
        ..clear()
        ..addAll(next);
      _error = null;
    } on ApiException catch (e) {
      _error = e.message;
    } finally {
      _inFlight = false;
      if (mounted) setState(() => _loading = false);
    }
  }

  void _selectTab(bool closed) {
    kShowClosedPositions = closed;
    setState(() => _showClosed = closed);
    if (closed) {
      // Entering Closed: fetch the trade lists the timer skips, and stop the timer.
      _timer?.cancel();
      _load();
    } else {
      _load(withClosed: false);
      _syncTimer();
    }
  }

  /// The card opens the chart; Exit stays a button of its own.
  Future<void> _openChart(Map<String, dynamic> pos) async {
    final key = pos['instrument_key'] as String?;
    if (key == null) return;
    final symbol = (pos['symbol'] as String?)?.isNotEmpty == true
        ? pos['symbol'] as String
        : key;
    await Navigator.of(context).push(
      MaterialPageRoute(
        builder: (_) =>
            ChartPage(api: widget.api, instrumentKey: key, symbol: symbol),
      ),
    );
  }

  /// Exit opens the sell ticket for this position (Limit, Market, Stop-loss, partial quantity).
  /// Exit All Now lives on the ticket, behind its own confirmation.
  Future<void> _exit(Map<String, dynamic> pos) async {
    final symbol = (pos['symbol'] as String?)?.isNotEmpty == true
        ? pos['symbol'] as String
        : (pos['instrument_key'] as String? ?? '—');
    final changed = await Navigator.of(context).push<bool>(
      MaterialPageRoute(
        fullscreenDialog: true,
        builder: (_) => ExitTicketPage(
          api: widget.api,
          tradeId: pos['trade_id'] as String,
          symbol: symbol,
        ),
      ),
    );
    if (changed == true) await _load();
  }

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final sections = <Widget>[];
    for (final name in _names) {
      final r = _readouts[name];
      if (r == null) continue;
      final positions = [
        for (final p in (r['positions'] as List? ?? const []))
          Map<String, dynamic>.from(p as Map),
      ];
      if (positions.isEmpty) continue; // no open positions: no section
      sections.add(
        _Section(
          name: name,
          positions: positions,
          totalGross: r['unrealised_gross'] as String?,
          collapsed: _Collapse.open[name] ?? false,
          onToggle: () => setState(
            () => _Collapse.open[name] = !(_Collapse.open[name] ?? false),
          ),
          onExit: _exit,
          onChart: _openChart,
        ),
      );
    }
    final noOpen = !_loading && _error == null && sections.isEmpty;
    final openCount = _readouts.values.fold<int>(
      0,
      (n, r) => n + ((r['positions'] as List?)?.length ?? 0),
    );

    // Closed trades grouped by portfolio, in the same order as the open groups. A group total is
    // the sum of what the cards show; one unknown figure makes it unknown, never a partial sum.
    final byPortfolio = <String, List<Map<String, dynamic>>>{};
    for (final t in _closed) {
      byPortfolio
          .putIfAbsent((t['portfolio'] as String?) ?? '', () => [])
          .add(t);
    }
    final closedSections = <Widget>[];
    for (final name in [
      ..._names,
      ...byPortfolio.keys.where((n) => !_names.contains(n)),
    ]) {
      final trades = byPortfolio[name];
      if (trades == null || trades.isEmpty) continue;
      double? net = 0;
      for (final t in trades) {
        final v = _number(t['realised_net']);
        if (v == null) {
          net = null;
          break;
        }
        net = (net ?? 0) + v;
      }
      closedSections.add(
        _ClosedSection(
          name: name,
          trades: trades,
          totalNet: net,
          collapsed: _Collapse.closed[name] ?? true,
          onToggle: () => setState(
            () => _Collapse.closed[name] = !(_Collapse.closed[name] ?? true),
          ),
          onChart: _openChart,
        ),
      );
    }

    return RefreshIndicator(
      onRefresh: _load,
      child: ListView(
        padding: const EdgeInsets.fromLTRB(16, 12, 16, 24),
        children: [
          SegmentedButton<bool>(
            showSelectedIcon: false,
            segments: [
              ButtonSegment(value: false, label: Text('Open ($openCount)')),
              ButtonSegment(
                value: true,
                label: Text('Closed (${_closed.length})'),
              ),
            ],
            selected: {_showClosed},
            onSelectionChanged: (s) => _selectTab(s.first),
          ),
          const SizedBox(height: 12),
          if (_error != null)
            Padding(
              padding: const EdgeInsets.only(bottom: 8),
              child: Text(_error!, style: TextStyle(color: scheme.error)),
            ),
          if (_loading && _readouts.isEmpty && _closed.isEmpty)
            const Padding(
              padding: EdgeInsets.all(24),
              child: Center(child: CircularProgressIndicator()),
            ),
          if (_showClosed) ...[
            if (!_loading && _closed.isEmpty)
              _emptyState(scheme, 'No closed positions yet.', Icons.history)
            else
              ...closedSections,
          ] else ...[
            if (noOpen)
              _emptyState(
                scheme,
                'No open positions.',
                Icons.pie_chart_outline,
              ),
            ...sections,
          ],
        ],
      ),
    );
  }

  Widget _emptyState(ColorScheme scheme, String text, IconData icon) => Padding(
    padding: const EdgeInsets.symmetric(vertical: 40),
    child: Column(
      children: [
        Icon(icon, size: 40, color: scheme.outline),
        const SizedBox(height: 8),
        Text(text, style: TextStyle(color: scheme.onSurfaceVariant)),
      ],
    ),
  );
}

/// A portfolio's header: its colour, its name, its money total on the right, the count, and a
/// caret. Tapping it folds the group away.
class _GroupHeader extends StatelessWidget {
  const _GroupHeader({
    required this.name,
    required this.color,
    required this.label,
    required this.amount,
    required this.amountValue,
    required this.collapsed,
    required this.onToggle,
  });
  final String name;
  final Color color;
  final String label;
  final String amount;
  final double? amountValue;
  final bool collapsed;
  final VoidCallback onToggle;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final tt = Theme.of(context).textTheme;
    const tabular = [FontFeature.tabularFigures()];
    return InkWell(
      onTap: onToggle,
      borderRadius: BorderRadius.circular(8),
      child: Padding(
        padding: const EdgeInsets.symmetric(vertical: 6),
        child: Row(
          children: [
            Container(
              width: 4,
              height: 18,
              decoration: BoxDecoration(
                color: color,
                borderRadius: BorderRadius.circular(2),
              ),
            ),
            const SizedBox(width: 8),
            Expanded(
              child: Text(
                name,
                overflow: TextOverflow.ellipsis,
                style: tt.titleMedium?.copyWith(fontWeight: FontWeight.w700),
              ),
            ),
            const SizedBox(width: 6),
            Text(
              amount,
              style: tt.bodyMedium?.copyWith(
                fontWeight: FontWeight.w700,
                fontFeatures: tabular,
                color: _pnlColour(amountValue, scheme),
              ),
            ),
            const SizedBox(width: 8),
            TagChip(label: label, color: color),
            Icon(
              collapsed ? Icons.chevron_right : Icons.expand_more,
              size: 18,
              color: scheme.onSurfaceVariant,
            ),
          ],
        ),
      ),
    );
  }
}

/// Open positions of one portfolio, with the portfolio's gross running P&L in the header.
class _Section extends StatelessWidget {
  const _Section({
    required this.name,
    required this.positions,
    required this.totalGross,
    required this.collapsed,
    required this.onToggle,
    required this.onExit,
    required this.onChart,
  });
  final String name;
  final List<Map<String, dynamic>> positions;
  final String? totalGross;
  final bool collapsed;
  final VoidCallback onToggle;
  final void Function(Map<String, dynamic> pos) onExit;
  final void Function(Map<String, dynamic> pos) onChart;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final color = Brand.portfolio(name);
    return Padding(
      padding: const EdgeInsets.only(bottom: 20),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          _GroupHeader(
            name: name,
            color: color,
            label:
                '${positions.length} ${positions.length == 1 ? 'position' : 'positions'}',
            amount: signedInr(totalGross),
            amountValue: _number(totalGross),
            collapsed: collapsed,
            onToggle: onToggle,
          ),
          if (!collapsed) ...[
            const SizedBox(height: 10),
            for (final p in positions)
              _PositionCard(
                pos: p,
                color: color,
                scheme: scheme,
                onExit: () => onExit(p),
                onChart: () => onChart(p),
              ),
          ],
        ],
      ),
    );
  }
}

/// The closed trades of one portfolio, with their realised net in the header. Folded by default:
/// these only accumulate.
class _ClosedSection extends StatelessWidget {
  const _ClosedSection({
    required this.name,
    required this.trades,
    required this.totalNet,
    required this.collapsed,
    required this.onToggle,
    required this.onChart,
  });
  final String name;
  final List<Map<String, dynamic>> trades;
  final double? totalNet;
  final bool collapsed;
  final VoidCallback onToggle;
  final void Function(Map<String, dynamic> trade) onChart;

  @override
  Widget build(BuildContext context) {
    final color = Brand.portfolio(name);
    return Padding(
      padding: const EdgeInsets.only(bottom: 20),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          _GroupHeader(
            name: name,
            color: color,
            label:
                '${trades.length} ${trades.length == 1 ? 'trade' : 'trades'}',
            amount: totalNet == null ? '—' : signedInr(totalNet),
            amountValue: totalNet,
            collapsed: collapsed,
            onToggle: onToggle,
          ),
          if (!collapsed) ...[
            const SizedBox(height: 10),
            for (final t in trades)
              _ClosedCard(trade: t, onChart: () => onChart(t)),
          ],
        ],
      ),
    );
  }
}

class _PositionCard extends StatelessWidget {
  const _PositionCard({
    required this.pos,
    required this.color,
    required this.scheme,
    required this.onExit,
    required this.onChart,
  });
  final Map<String, dynamic> pos;
  final Color color;
  final ColorScheme scheme;
  final VoidCallback onExit;
  final VoidCallback onChart;

  @override
  Widget build(BuildContext context) {
    final tt = Theme.of(context).textTheme;
    final symbol = (pos['symbol'] as String?)?.isNotEmpty == true
        ? pos['symbol'] as String
        : (pos['instrument_key'] as String? ?? '—');
    final qty = pos['qty'];
    final hasStop = pos['stop'] != null;
    final pnlColour = _pnlColour(_number(pos['pnl_gross']), scheme);
    const tabular = [FontFeature.tabularFigures()];

    return Card(
      margin: const EdgeInsets.only(bottom: 10),
      clipBehavior: Clip.antiAlias,
      child: InkWell(
        onTap: onChart,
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
                      Row(
                        children: [
                          Expanded(
                            child: Text(
                              symbol,
                              style: tt.titleMedium?.copyWith(
                                fontWeight: FontWeight.w700,
                              ),
                            ),
                          ),
                          TagChip(label: 'Qty $qty', color: scheme.primary),
                        ],
                      ),
                      const SizedBox(height: 12),
                      Row(
                        children: [
                          _Metric(
                            label: 'Avg cost',
                            value: price(pos['avg_cost'] as String?),
                            tabular: tabular,
                          ),
                          _Metric(
                            label: 'Mark',
                            value: price(pos['mark'] as String?),
                            tabular: tabular,
                          ),
                          _Metric(
                            label: 'Stop',
                            value: hasStop
                                ? price(pos['stop'] as String?)
                                : 'None',
                            tabular: tabular,
                            color: hasStop ? Brand.sell : scheme.outline,
                          ),
                          _Metric(
                            label: 'Risk',
                            value: price(pos['planned_risk'] as String?),
                            tabular: tabular,
                          ),
                        ],
                      ),
                      const SizedBox(height: 10),
                      Row(
                        children: [
                          Text('Running P&L', style: tt.labelSmall),
                          const SizedBox(width: 8),
                          Text(
                            signedInr(pos['pnl_gross']),
                            style: tt.titleSmall?.copyWith(
                              fontWeight: FontWeight.w700,
                              color: pnlColour,
                              fontFeatures: tabular,
                            ),
                          ),
                          if (pos['pnl_pct'] != null) ...[
                            const SizedBox(width: 6),
                            Text(
                              pct(pos['pnl_pct']),
                              style: tt.labelSmall?.copyWith(color: pnlColour),
                            ),
                          ],
                        ],
                      ),
                      const SizedBox(height: 10),
                      Align(
                        alignment: Alignment.centerRight,
                        child: OutlinedButton.icon(
                          onPressed: onExit,
                          icon: const Icon(Icons.logout, size: 16),
                          label: const Text('Exit'),
                          style: OutlinedButton.styleFrom(
                            foregroundColor: scheme.error,
                          ),
                        ),
                      ),
                    ],
                  ),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

/// One closed trade: exit date, exit method, realised P&L, holding period.
class _ClosedCard extends StatelessWidget {
  const _ClosedCard({required this.trade, required this.onChart});
  final Map<String, dynamic> trade;
  final VoidCallback onChart;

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
    final pnlColor = pnl > 0
        ? Brand.buy
        : (pnl < 0 ? Brand.sell : scheme.outline);
    final exitHow = trade['exit_how'] as String?;
    const tabular = [FontFeature.tabularFigures()];

    return Card(
      margin: const EdgeInsets.only(bottom: 10),
      clipBehavior: Clip.antiAlias,
      child: InkWell(
        onTap: onChart,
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
                      Row(
                        children: [
                          Expanded(
                            child: Text(
                              symbol,
                              style: tt.titleMedium?.copyWith(
                                fontWeight: FontWeight.w700,
                              ),
                            ),
                          ),
                          TagChip(
                            label: 'Exited ${_dateLabel(closedMs)}',
                            color: scheme.primary,
                          ),
                        ],
                      ),
                      const SizedBox(height: 8),
                      Wrap(
                        spacing: 6,
                        runSpacing: 6,
                        children: [
                          TagChip(label: portfolio, color: color),
                          if (exitHow == 'STOP')
                            TagChip(label: 'Stop hit', color: Brand.sell)
                          else if (exitHow == 'MANUAL')
                            TagChip(
                              label: 'Manual exit',
                              color: scheme.primary,
                            ),
                          if (openedMs != null && closedMs != null)
                            TagChip(
                              label: 'Held ${_holdLabel(openedMs, closedMs)}',
                              color: scheme.outline,
                            ),
                        ],
                      ),
                      const SizedBox(height: 12),
                      Row(
                        children: [
                          _Metric(
                            label: 'Entry',
                            value: price(trade['entry_price'] as String?),
                            tabular: tabular,
                            color: Brand.buy,
                          ),
                          _Metric(
                            label: 'Exit',
                            value: price(trade['exit_price'] as String?),
                            tabular: tabular,
                            color: Brand.sell,
                          ),
                        ],
                      ),
                      const SizedBox(height: 10),
                      Row(
                        children: [
                          _Metric(
                            label: 'Gross',
                            value: signedInr(trade['realised_gross']),
                            tabular: tabular,
                          ),
                          _Metric(
                            label: 'Charges',
                            value: inr(trade['charges']),
                            tabular: tabular,
                          ),
                          _Metric(
                            label: 'Net',
                            value: signedInr(trade['realised_net']),
                            tabular: tabular,
                            color: pnlColor,
                          ),
                        ],
                      ),
                    ],
                  ),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

const _months = [
  'Jan',
  'Feb',
  'Mar',
  'Apr',
  'May',
  'Jun',
  'Jul',
  'Aug',
  'Sep',
  'Oct',
  'Nov',
  'Dec',
];

/// Dates shown in IST (UTC+5:30), the trading calendar.
DateTime _ist(int ms) => DateTime.fromMillisecondsSinceEpoch(
  ms,
  isUtc: true,
).add(const Duration(hours: 5, minutes: 30));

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

double? _number(Object? value) {
  if (value == null) return null;
  if (value is num) return value.toDouble();
  return double.tryParse(value.toString());
}

/// Green for a gain, red for a loss, muted for flat or unknown.
Color _pnlColour(double? value, ColorScheme scheme) =>
    value == null || value == 0
    ? scheme.outline
    : (value > 0 ? Brand.buy : Brand.sell);

class _Metric extends StatelessWidget {
  const _Metric({
    required this.label,
    required this.value,
    required this.tabular,
    this.color,
  });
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
          Text(
            value,
            style: tt.bodyMedium?.copyWith(
              fontFeatures: tabular,
              color: color,
              fontWeight: FontWeight.w600,
            ),
          ),
        ],
      ),
    );
  }
}
