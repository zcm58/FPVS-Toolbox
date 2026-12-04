function barnes_letswave_reference(letswave, manifest, output_dir, raw_root)
% Reference-only replay of the study's archived Letswave 6 instructions.
% The GUI workflow never imports this file or its output.
addpath(fullfile(letswave,'RLW'), fullfile(letswave,'internal'), ...
        fullfile(letswave,'LW'), fullfile(letswave,'external','fieldtrip'));
files = readtable(manifest, 'TextType','string');
if nargin>=4, files.file=fullfile(raw_root,files.file); end
assert(height(files)==87 && numel(unique(files.file))==87);
keys = unique(files(:,{'participant','condition'}),'rows');
cfg = LW_FFT('default');
assert(strcmp(cfg.parameters.output,'amplitude') && cfg.parameters.normalize==1 && cfg.parameters.half_spectrum==1);
files.shorter_padding = false(height(files),1);
for j=1:height(keys)
    pid = keys.participant(j); condition=keys.condition(j);
    trials=files(files.participant==pid & files.condition==condition,:);
    trials=sortrows(trials,'repetition');
    assert(isequal(trials.repetition,(1:3)'));
    for k=1:height(trials)
        [h,x]=RLW_import_BDF(char(trials.file(k)));
        labels={h.chanlocs(1:64).labels};
        assert(strcmp(labels{1},'A1') && strcmp(labels{64},'B32') && h.xstep==1/2048);
        % Non-scalp channels do not contribute to the scalp reference.
        h.chanlocs=h.chanlocs(1:64); h.datasize(2)=64; x=x(:,1:64,:,:,:,:);
        assert(sum(strcmp({h.events.code},'255'))==1);
        fprintf('Trial %s; start %.5f; length %.5f\n',trials.file(k), h.events(find(strcmp({h.events.code},'255'),1)).latency, h.datasize(6)*h.xstep);
        [h,x]=RLW_FFT_filter(h,x,'filter_type','bandpass','low_cutoff',0.1,'high_cutoff',100,'low_width',0.01,'high_width',1);
        onset=h.events(strcmp({h.events.code},'255')).latency;
        % The retained grid starts 2 s after the marker. Only unused padding
        % may be shortened, and only by whole seconds to preserve grid phase.
        before=min(2,floor(onset));
        after=min(64,floor(h.datasize(6)*h.xstep-onset));
        assert(after>=62, 'Missing retained samples in %s', trials.file(k));
        files.shorter_padding(files.file==trials.file(k))=before~=2 || after~=64;
        [h,x]=RLW_segmentation(h,x,{'255'},'x_start',-before,'x_duration',before+after);
        assert(any(strcmp({h.events.code},'255')) && any(x(:)~=0));
        [h,x]=RLW_resample(h,x,'resample_x',1,'x_sampling_rate',250,'interpolation_method','linear');
        [h,x]=RLW_rereference(h,x,'apply_list',labels,'reference_list',labels);
        [h,x]=RLW_segmentation(h,x,{'255'},'x_start',2,'x_duration',14999/250);
        assert(h.datasize(6)==14999 && h.datasize(1)==1, 'Unexpected last epoch for %s: %s, events %s', trials.file(k), mat2str(h.datasize), strjoin({h.events.code}, ','));
        all_trials(k,:,:,:,:,:) = x;
    end
    h.datasize(1)=3;
    [h,wave]=RLW_average_epochs(h,all_trials,'operation','average');
    [h,spectrum]=RLW_FFT(h,wave,'output',cfg.parameters.output, ...
                          'half_spectrum',cfg.parameters.half_spectrum,'normalize',cfg.parameters.normalize);
    amplitude_uv=squeeze(spectrum); frequency_hz=(0:h.datasize(6)-1)*h.xstep;
    save(fullfile(output_dir,sprintf('P%02d_%s.mat',pid,condition)),'amplitude_uv','frequency_hz','labels');
    writetable(files,fullfile(output_dir,'trial_padding.csv'));
    fprintf('Saved %d/%d: P%02d %s\n',j,height(keys),pid,condition);
end
end
