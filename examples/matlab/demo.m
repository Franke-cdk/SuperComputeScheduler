% Original minimal script. Requires MATLAB; no third-party toolbox needed.
x = 1:4;
y = x.^2;
output_dir = getenv('SCS_OUTPUT_DIR');
assert(~isempty(output_dir), 'SCS_OUTPUT_DIR must be set by the worker');
save(fullfile(output_dir, 'squares.mat'), 'x', 'y');
fig = figure('Visible', 'off');
plot(x, y, '-o'); xlabel('x'); ylabel('x squared');
exportgraphics(fig, fullfile(output_dir, 'squares.png'));
close(fig);
assert(sum(y) == 30);
fprintf('sum_squares=%g\n', sum(y));
