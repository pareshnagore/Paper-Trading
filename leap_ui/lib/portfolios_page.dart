import 'package:flutter/material.dart';

import 'api.dart';
import 'order_sheet.dart' show kPortfolios;
import 'theme.dart';

/// Portfolios: one card per portfolio with capital in use, total capital, return/ROI and the
/// number of open positions. All figures are gross (charges excluded, v1).
class PortfoliosPage extends StatefulWidget {
  const PortfoliosPage({super.key, required this.api});
  final Api api;

  @override
  State<PortfoliosPage> createState() => _PortfoliosPageState();
}

class _PortfoliosPageState extends State<PortfoliosPage> {
  static const _order = kPortfolios;
  final Map<String, Map<String, dynamic>> _summaries = {};
  String? _error;
  bool _loading = true;

  /// Every portfolio the backend returned, in a stable order (unknown names last).
  List<String> get _names => [..._order, ..._summaries.keys.where((n) => !_order.contains(n))];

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
      for (final p in pfs) {
        next[p['name'] as String] = await widget.api.portfolioSummary(p['id'] as String);
      }
      _summaries
        ..clear()
        ..addAll(next);
      _error = null;
    } on ApiException catch (e) {
      _error = e.message;
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return RefreshIndicator(
      onRefresh: _load,
      child: ListView(
        padding: const EdgeInsets.fromLTRB(16, 12, 16, 24),
        children: [
          if (_error != null)
            Padding(
              padding: const EdgeInsets.only(bottom: 8),
              child: Text(_error!, style: TextStyle(color: scheme.error)),
            ),
          if (_loading && _summaries.isEmpty)
            const Padding(
                padding: EdgeInsets.all(24), child: Center(child: CircularProgressIndicator())),
          for (final name in _names)
            if (_summaries[name] != null)
              _PortfolioCard(name: name, s: _summaries[name]!),
        ],
      ),
    );
  }
}

class _PortfolioCard extends StatelessWidget {
  const _PortfolioCard({required this.name, required this.s});
  final String name;
  final Map<String, dynamic> s;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final tt = Theme.of(context).textTheme;
    final color = Brand.portfolio(name);
    final initial = _num(s['initial_capital']);
    final used = _num(s['used_capital']);
    final equity = _num(s['equity']);
    final pnl = s['total_pnl_gross'] as String?;
    final roi = s['roi_pct'] as String?;
    final unvalued = s['unvalued'] == true;
    final positions = s['positions'] as int? ?? 0;
    final usedPct = (initial != null && initial > 0 && used != null)
        ? (used / initial).clamp(0.0, 1.0)
        : 0.0;
    final pnlNum = pnl == null ? null : double.tryParse(pnl);
    final pnlValue = pnlNum ?? 0.0;
    final pnlColor = pnlNum == null
        ? scheme.onSurfaceVariant
        : (pnlNum >= 0 ? Brand.buy : Brand.sell);

    return Card(
      margin: const EdgeInsets.only(bottom: 14),
      clipBehavior: Clip.antiAlias,
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(children: [
              Container(
                  width: 4,
                  height: 20,
                  decoration: BoxDecoration(color: color, borderRadius: BorderRadius.circular(2))),
              const SizedBox(width: 8),
              Text(name, style: tt.titleLarge?.copyWith(fontWeight: FontWeight.w700)),
              const Spacer(),
              TagChip(
                  label: '$positions ${positions == 1 ? 'position' : 'positions'}', color: color),
            ]),
            const SizedBox(height: 14),
            Row(children: [
              Expanded(
                child: _Stat(label: 'Used capital', value: _inr(used), sub: 'of ${_inr(initial)}'),
              ),
              Expanded(
                child: _Stat(label: 'Equity', value: _inr(equity), sub: 'cash + marks'),
              ),
            ]),
            const SizedBox(height: 12),
            ClipRRect(
              borderRadius: BorderRadius.circular(6),
              child: LinearProgressIndicator(
                value: usedPct,
                minHeight: 8,
                color: color,
                backgroundColor: color.withValues(alpha: 0.14),
              ),
            ),
            const SizedBox(height: 4),
            Text('${(usedPct * 100).toStringAsFixed(1)}% of capital in use',
                style: tt.bodySmall?.copyWith(color: scheme.onSurfaceVariant)),
            const Divider(height: 24),
            Row(children: [
              Expanded(
                child: _Stat(
                  label: 'Return',
                  value: pnlNum == null
                      ? '—'
                      : '${pnlValue >= 0 ? '+' : ''}${_inr(pnlValue)}',
                  valueColor: pnlColor,
                  sub: unvalued ? 'some positions have no fresh mark' : 'gross, realised + open',
                ),
              ),
              Expanded(
                child: _Stat(
                  label: 'ROI',
                  value: roi == null ? '—' : '$roi%',
                  valueColor: pnlColor,
                  sub: 'on total capital',
                ),
              ),
            ]),
          ],
        ),
      ),
    );
  }
}

class _Stat extends StatelessWidget {
  const _Stat({required this.label, required this.value, this.sub, this.valueColor});
  final String label;
  final String value;
  final String? sub;
  final Color? valueColor;

  @override
  Widget build(BuildContext context) {
    final tt = Theme.of(context).textTheme;
    final scheme = Theme.of(context).colorScheme;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(label, style: tt.labelMedium?.copyWith(color: scheme.onSurfaceVariant)),
        const SizedBox(height: 2),
        Text(value,
            style: tt.titleMedium?.copyWith(
                fontWeight: FontWeight.w700,
                color: valueColor,
                fontFeatures: const [FontFeature.tabularFigures()])),
        if (sub != null)
          Text(sub!, style: tt.bodySmall?.copyWith(color: scheme.onSurfaceVariant)),
      ],
    );
  }
}

double? _num(Object? v) => v == null ? null : double.tryParse(v.toString());

String _inr(double? v) {
  if (v == null) return '—';
  final neg = v < 0;
  final whole = v.abs().toStringAsFixed(0);
  // Indian grouping: last three digits, then pairs.
  String grouped;
  if (whole.length <= 3) {
    grouped = whole;
  } else {
    final last3 = whole.substring(whole.length - 3);
    var rest = whole.substring(0, whole.length - 3);
    final parts = <String>[];
    while (rest.length > 2) {
      parts.insert(0, rest.substring(rest.length - 2));
      rest = rest.substring(0, rest.length - 2);
    }
    if (rest.isNotEmpty) parts.insert(0, rest);
    grouped = '${parts.join(',')},$last3';
  }
  return '${neg ? '-' : ''}₹$grouped';
}
