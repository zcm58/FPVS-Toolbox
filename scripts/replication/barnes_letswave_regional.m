function barnes_letswave_regional(letswave, output_dir)
% Independent analysis of the saved reference spectra using Letswave itself.
addpath(fullfile(letswave,'RLW'));
files=dir(fullfile(output_dir,'P*.mat'));
assert(numel(files)==29);
participant=strings(0); condition=strings(0); region=strings(0);
snr=[]; highest_snr=[];
article_snr=[]; article_z=[]; article_rank=[];
for j=1:numel(files)
    f=load(fullfile(output_dir,files(j).name));
    stem=extractBefore(string(files(j).name),'.mat');
    a=reshape(f.amplitude_uv,[1 64 1 1 1 numel(f.frequency_hz)]);
    [~,response]=RLW_SNR(struct(),a,'xstart',2,'xend',10,'operation','snr','num_extreme',1);
    response=squeeze(response);
    names=["Left","Right","Oz"];
    channels={{'A22','A23','A25','A26','A27'},{'B27','B28','B30','B31','B32'},{'A29'}};
    for r=1:numel(names)
        selected=ismember(f.labels,channels{r});
        assert(sum(selected)==numel(channels{r}));
        targets=[2,4,6];
        if r==3, targets=10; end
        profile=zeros(numel(targets),21);
        article_signal=zeros(numel(targets),1);
        article_z_profile=zeros(numel(targets),23);
        for h=1:numel(targets)
            [~,center]=min(abs(f.frequency_hz-targets(h)));
            profile(h,:)=mean(response(selected,center+(-10:10)),1);
            for offset=-11:11
                b=center+offset;
                neighbors=sort(f.amplitude_uv(selected,b+[-11:-2,2:11]),2);
                retained=neighbors(:,1:end-1);
                base=mean(retained,2);
                z=(f.amplitude_uv(selected,b)-base)./std(retained,0,2);
                article_z_profile(h,offset+12)=mean(z);
                if offset==0, article_signal(h)=mean(f.amplitude_uv(selected,b)./base); end
            end
        end
        profile=mean(profile,1);
        participant(end+1,1)=extractBefore(stem,'_');
        condition(end+1,1)=extractAfter(stem,'_');
        region(end+1,1)=names(r); snr(end+1,1)=profile(11);
        highest_snr(end+1,1)=profile(11)>max(profile([1:10,12:21]));
        z=mean(article_z_profile,1);
        flanks=sort(z([1:10,14:23]));
        article_snr(end+1,1)=mean(article_signal); article_z(end+1,1)=z(12);
        article_rank(end+1,1)=z(12)>flanks(end-1);
    end
end
writetable(table(participant,condition,region,snr,highest_snr),fullfile(output_dir,'responses.csv'));
writetable(table(participant,condition,region,article_snr,article_z,article_rank),fullfile(output_dir,'article_responses.csv'));
end
