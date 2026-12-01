function author_replay(root, precision_control)
% Independent replay of Baker et al. (2025) for each deposited cleaned .set.
% Uses the authors' unmodified numerical MATLAB code through the FFT and
% their original normalization function at every contributing ROI/channel/bin.
% Source version identifiers and digests are in code_manifest.json.
if nargin == 0, root=fileparts(mfilename('fullpath')); end
if nargin < 2, precision_control=false; end
clean=fullfile(root,'..','clean'); output=fullfile(root,'matlab');
if precision_control, output=fullfile(root,'matlab_double_control'); end
if ~exist(output, 'dir'), mkdir(output); end
eeglab_root=fullfile(root,'eeglab');
addpath(root,eeglab_root,genpath(fullfile(eeglab_root,'functions')));
addpath(genpath(fullfile(eeglab_root,'plugins')));
addpath(fullfile(root,'compat'),'-begin');
author_code=fileread(fullfile(root,'spectra_analysis_mk2.m'));
start=strfind(author_code,'%reref to average'); stop=strfind(author_code,'%add unbaselined data to structure');
assert(isscalar(start)&&isscalar(stop)); numerical=author_code(start:stop-1);
if precision_control
    % Preserve the original average-reference signal algorithm; bypass pop_reref
    % metadata updates that may restore single precision on historical .set data.
    old='EEG = pop_reref( EEG, []);';
    assert(contains(numerical,old));
    numerical=strrep(numerical,old,'EEG.data = reref(double(EEG.data), []);');
end
start=strfind(author_code,'subject_list ='); stop=strfind(author_code,'% 27 has bad accuracy');
eval(author_code(start:stop-1));
condition_labels={'HN','HS','AN','AS'};
roi_labels={{'TP7','P7','P5','PO7','PO5','PO3'},{'Oz','POz','O1','O2'},{'TP8','P8','P6','PO8','PO6','PO4'}};
odd=[1.2 2.4 3.6 4.8 7.2]; base=[6 12 18 24 30 36];
for subject_index=1:numel(subject_list)
    subject=subject_list{subject_index};
    final_file=fullfile(output,[subject '.mat']);
    if isfile(final_file), continue; end
    filename=[subject '_0.1_100_epoched_ica_pruned_chaninterp.set'];
    deadline=tic;
    while ~isfile(fullfile(clean,filename)) || (strcmp(subject,'034') && ~isfile(fullfile(clean,strrep(filename,'.set','.fdt'))))
        if toc(deadline)>1800, error('Missing checked input %s',filename); end
        pause(2);
    end
    EEG=pop_loadset(filename,clean);
    assert(numel(EEG.event)==EEG.trials);
    assert(isequal(double([EEG.event.epoch]),1:EEG.trials));
    original_points=EEG.pnts;
    evalc(numerical); % Directly executes original crop, trial selection, EEG channel averaging and FFT.
    labels={EEG.chanlocs.labels}; frequency_hz=f;
    all_values={happy_neutral_spectra,happy_smile_spectra,angry_neutral_spectra,angry_smile_spectra};
    amplitude_uv=permute(cat(3,all_values{:}),[3,1,2]);
    if precision_control, assert(isa(amplitude_uv,'double')); end
    targets=[odd base]; bins=arrayfun(@(v)find(f==v),targets);
    stats_row=zeros(1,24,'like',amplitude_uv); ntrials=zeros(1,4);
    for c=1:4
        ntrials(c)=sum(strcmp({EEG.event.type},condition_labels{c}));
        for r=1:numel(roi_labels)
            [present,idx]=ismember(roi_labels{r},labels);
            assert(all(present));
            bca=zeros(length(idx),length(targets),'like',amplitude_uv);
            for k=1:length(idx)
                spectrum=all_values{c}(idx(k),:);
                for j=1:length(targets)
                    neighborhood=spectrum(bins(j)-12:bins(j)+12);
                    normalized=normalize_spectra(neighborhood,2);
                    bca(k,j)=normalized(13);
                end
                if subject_index==1 && c==1 && r==1 && k==1
                    whole=normalize_spectra(spectrum,2);
                    assert(isequal(whole(bins),bca(k,:)));
                end
            end
            channel_mean=mean(bca,1);
            stats_row((r-1)*4+c)=sum(channel_mean(1:length(odd)));
            stats_row(12+(r-1)*4+c)=sum(channel_mean(length(odd)+1:end));
        end
    end
    n_samples=N; rate=Fs;
    temp=fullfile(output,[subject '.partial.mat']);
    save(temp,'amplitude_uv','frequency_hz','labels','condition_labels','stats_row','subject','ntrials','n_samples','rate','original_points','-v6');
    movefile(temp,final_file);
    fprintf('FINISHED SUBJECT %s: %d x %d x %d %s -> %s\n',subject,size(amplitude_uv),class(amplitude_uv),final_file);
end
end
