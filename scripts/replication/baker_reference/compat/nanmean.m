function value=nanmean(data)
% Original study helper calls nanmean on a vector. Base MATLAB equivalent.
assert(isvector(data)); value=mean(data,'omitnan');
end
