function report = replay_301(lo_width, hi_width, notch_width, storage_rounding, temporal_filter, lower_hz, order, notch_count, run_label)
% Run from this folder with matlab -batch "replay_301" -noFigureWindows
% Replays the archived LW6 parameters with independent calls to original
% Letswave functions. The first-stage widths are hypotheses exposed here.
arguments
  lo_width = 0.05
  hi_width = 5
  notch_width = 0.5
  storage_rounding = true
  temporal_filter = 'fft'
  lower_hz = 0.1
  order = 4
  notch_count = 3
  run_label = ''
end
root = fileparts(mfilename('fullpath'));
addpath(fullfile(root,'source_letswave5'), fullfile(root,'source_letswave6'));
input = fullfile(root,'..','input');
raw = load(fullfile(input,'raw_header.lw5'),'-mat');
raw_sig = load(fullfile(input,'raw_signal.mat'), 'data');
h = raw.header;
history = load(fullfile(input,'reference_header.lw6'),'-mat');
expected_header = history.header;
steps = expected_header.history;
par = @(i) steps(i).configuration.parameters;
target = load(fullfile(input,'reference_spectrum.mat'),'data');
target = squeeze(target.data);
if storage_rounding
    stored = @(x) double(single(x));
else
    stored = @(x) double(x);
end
% Direct MATLAB implementation from GLW_FFTfilter's Process callback. The
% LW5 loader uses double, and the on-disk outputs use single. Its iFFT
% does not discard imaginary values introduced by its filter windows.
[h,x] = LW_downsample(h, double(raw_sig.data), 4, 1, 1);
clear raw_sig
switch temporal_filter
    case 'fft'
        time_header = h;
        [h,x] = LW_FFT(h, stored(x), 'complex', 0, 'no');
        v = LW_buildFFTbandpass(h, lower_hz, 100, lo_width, hi_width);
        [h,x] = LW_multiplyvector(h,x,v);
        [h,x] = LW_iFFT(h,x,time_header,0);
    case 'butter'
        [h,x] = LW_butter(h,stored(x),lower_hz,100,order,'bandpass');
    otherwise
        error('Unknown temporal filter')
end
[h,x] = LW_FFTnotch(h,stored(x),50,notch_width,notch_count);
% RLW_import_LW5 reproduces the channel labels and event records verbatim.
% Subsequent numeric stages do not depend on labels' topographic coordinates.
p = par(3);
[h,x] = RLW_segmentation(h,stored(x),p.event_labels,'x_start',p.x_start,'x_duration',p.x_duration);
[h,x] = RLW_arrange_channels(h,stored(x),par(4).channel_lbl);
p = par(6);
fprintf('ICA applies %d components across %d channels to %d segments\n', numel(p.IC_list),size(x,2),size(x,1));
[h,x] = RLW_ICA_apply_filter(h,stored(x),p.ICA_mm,p.ICA_um,p.IC_list);
for i=7:8
    p = par(i);
    [h,x] = RLW_interpolate_channel(h,stored(x),p.channel_to_interpolate,p.channels_to_average);
end
p = par(9);
[h,x] = RLW_rereference(h,stored(x),'apply_list',p.apply_list,'reference_list',p.reference_list);
p = par(10);
sets = RLW_segmentation2(h,stored(x),p.event_labels,'x_start',p.x_start,'x_duration',p.x_duration);
clear x
idx = find(strcmp(p.event_labels,'50'));
h = sets(idx).header;
report.number_code50_epochs = size(sets(idx).data,1);
[h,x] = RLW_average_epochs(h,stored(sets(idx).data),'operation',par(11).operation);
clear sets
report.time_samples = size(x,6);
report.imaginary_time_peak = max(abs(imag(x)),[],'all');
p = par(12);
[hf,s] = RLW_FFT(h,stored(x),'output',p.output,'half_spectrum',p.half_spectrum,'normalize',p.normalize);
spectrum = single(squeeze(s));
assert(isequaln(size(spectrum),size(target)));
assert(isequal({hf.chanlocs.labels}, {expected_header.chanlocs.labels}));
assert(hf.xstart==expected_header.xstart && hf.xstep==expected_header.xstep);
d = double(spectrum) - double(target);
report.matlab_version = version;
report.precision_roundtrip = storage_rounding;
report.low_transition_hz = lo_width;
report.filter = temporal_filter;
report.lower_hz = lower_hz;
report.butterworth_total_order = order;
report.high_transition_hz = hi_width;
report.notch_transition_hz = notch_width;
report.notch_count = notch_count;
report.raw_sample_rate = 1/raw.header.xstep;
report.fft_sample_rate = 1/h.xstep;
report.frequency_spacing = hf.xstep;
report.frequency_maximum = hf.xstart + (size(spectrum,2)-1)*hf.xstep;
report.channels = size(spectrum,1);
report.frequencies = size(spectrum,2);
report.total_values = numel(spectrum);
report.exact_values = nnz(spectrum==target);
report.exact_channels = nnz(all(spectrum==target,2));
assert(all(spectrum(:)>=0) && all(target(:)>=0) && all(isfinite(d(:))));
ulps = abs(double(typecast(spectrum(:),'uint32')) - double(typecast(target(:),'uint32')));
report.ulp_histogram_zero_one_two = [nnz(ulps==0), nnz(ulps==1), nnz(ulps==2)];
report.max_ulps = max(ulps);
report.max_abs = max(abs(d),[],'all');
report.rms = sqrt(mean(d.^2,'all'));
report.dc_max_abs = max(abs(d(:,1)));
report.dc_exact_channels = nnz(d(:,1)==0);
% The independent DFT check sums products directly in the time domain and
% never reads the author's spectrum. Includes DC, harmonics and last bin.
check_bins = [0 1 72 360 6000 size(spectrum,2)-1];
n = size(x,6);
replay_time = squeeze(stored(x));
direct = abs(replay_time * exp(-2i*pi*(0:n-1)'*(check_bins/n))) / (n/2);
report.direct_dft_bins_zero_based = check_bins;
report.direct_dft_max_abs_vs_unrounded_fft = max(abs(direct-squeeze(s(:,:,1,1,1,check_bins+1))),[],'all');
report.median_abs = median(abs(d),'all');
coeff = corrcoef(double(spectrum(:)),double(target(:)));
report.full_spectrum_correlation = coeff(1,2);
[~,worst] = max(abs(d(:)));
[ch,b] = ind2sub(size(d),worst);
report.worst_label = hf.chanlocs(ch).labels;
report.worst_frequency_hz = hf.xstart + (b-1)*hf.xstep;
report.target_amplitude_at_worst = double(target(ch,b));
report.replay_amplitude_at_worst = double(spectrum(ch,b));
freq = 0:1/60:report.frequency_maximum;
odd = find(ismembertol(freq,1.2:1.2:19.2,1e-10,'DataScale',1));
base = find(ismembertol(freq,6:6:48,1e-10,'DataScale',1));
report.tagged_max_abs = max(abs(d(:,union(odd,base))),[],'all');
report.target_channels = {hf.chanlocs.labels};
report.per_channel_max_abs = max(abs(d),[],2)';
report.exactly_equal = isequal(target,spectrum);
id = sprintf('replay_%s%g_O%d_L%g_H%g_N%g_R%d',temporal_filter,lower_hz,order,lo_width,hi_width,notch_width,storage_rounding);
if notch_count ~= 3
    id = sprintf('%s_k%d',id,notch_count);
end
id = [id run_label];
save(fullfile(root,[id '.mat']),'spectrum','report');
if strcmp(id,'replay_fft0.1_O4_L0.05_H5_N0.5_R1')
    save(fullfile(root,'matlab_pre_fft_301.mat'),'replay_time','-v7');
end
f = fopen(fullfile(root,[id '.json']),'w');
fprintf(f,'%s\n',jsonencode(report,'PrettyPrint',true));
fclose(f);
fprintf('RESULT %s max %.14g RMS %.14g exact %d/%d tags %.14g worst %s %gHz\n', ...
    id, report.max_abs, report.rms, report.exact_values, report.total_values, report.tagged_max_abs,...
    report.worst_label, report.worst_frequency_hz);
end
